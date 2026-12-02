#!/usr/bin/env python3
"""Claude Code PreToolUse hook for Bash (Issue #106, D4, D9, D10).

Denies gh writes that carry body text unless they run through
publication-check.py, and asks when the command form cannot be read.
Cooperative only: deliberate bypasses and non-Bash tools are out of scope.
"""
import json
from pathlib import Path
import re
import shlex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pubtext import Blocked, classify  # noqa: E402

WRAPPERS = {'env', 'command', 'time', 'nohup', 'exec', 'sudo', 'timeout', 'nice', 'stdbuf'}
SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh'}
OPAQUE = {'xargs', 'eval', 'source', '.', 'parallel'}
KEYWORDS = {'then', 'do', 'else', 'elif', 'if', 'while', 'until', '!', 'time'}
PUNCT = ';&|(){}'
HEREDOC = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
GH_WORD = re.compile(r'(^|[\s;&|(`])gh\s')
GH_WRITE = re.compile(r'\bgh\b.*\b(issue|pr)\s+(create|new|edit|comment|close|reopen|review)\b|\bgh\s+api\b', re.S)
SHELL_VALUE_OPTS = {'-o', '-O', '+o', '+O', '--rcfile', '--init-file'}
REASON = 'gh writes that carry body text must run through publication-check.py prepare/publish'
ORDER = {None: 0, 'ask': 1, 'deny': 2}


def worse(a, b):
    return a if ORDER[a] >= ORDER[b] else b


def heredocs(command):
    """Split out heredoc bodies; return (command without bodies, [(line head, body)])."""
    lines, kept, bodies, i = command.split('\n'), [], [], 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        for match in HEREDOC.finditer(line):
            if line[max(0, match.start()-1):match.start()] == '<' or line[match.end()-1:match.end()+1] == '<<':
                continue  # part of <<<
            if quoted_at(line, match.start()):
                continue  # "<<EOF" inside a string is not a heredoc
            tag, strip = match.group(3), match.group(1) == '-'
            body = []
            while i < len(lines) and (lines[i].lstrip('\t') if strip else lines[i]) != tag:
                body.append(lines[i])
                i += 1
            i += 1  # the terminator
            bodies.append((line[:match.start()] + ' ' + line[match.end():], '\n'.join(body)))
    return '\n'.join(kept), bodies


def quoted_at(text, position):
    """True when position is inside quotes; "$( ... opens an unquoted command context."""
    quote, stack, i = None, [], 0
    while i < position:
        ch = text[i]
        if ch == '\\' and quote != "'":
            i += 2
            continue
        if quote != "'" and text.startswith('$(', i):
            stack.append(quote)
            quote = None
            i += 2
            continue
        if ch == ')' and quote is None and stack:
            quote = stack.pop()
        elif ch in '\'"' and quote in (None, ch):
            quote = None if quote else ch
        i += 1
    return quote is not None


def mask_substitutions(command):
    """Replace $(...), ${...} and `...` outside single quotes with a placeholder word.

    Their contents are checked separately; left in place they split shlex segments.
    """
    out, i, quote = [], 0, None
    while i < len(command):
        ch = command[i]
        if quote == "'":
            quote = None if ch == "'" else quote
        elif ch == '\\':
            out.append(command[i:i+2])
            i += 2
            continue
        elif ch == "'" and quote is None:
            quote = "'"
        elif ch == '"':
            quote = None if quote == '"' else '"'
        elif ch == '`' or command.startswith('$(', i) or command.startswith('${', i):
            if ch == '`':
                end = command.find('`', i+1)
            else:
                pair = {'(': ')', '{': '}'}[command[i+1]]
                depth, end = 1, i+2
                while end < len(command) and depth:
                    depth += {command[i+1]: 1, pair: -1}.get(command[end], 0)
                    end += 1
                if depth:
                    raise ValueError('unterminated substitution')
                end -= 1
            if end < 0:
                raise ValueError('unterminated substitution')
            out.append('SUBST')
            i = end + 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def substitutions(command):
    """Contents of $(...) and `...` outside single quotes (one level; nested ones recurse)."""
    found, i, quote = [], 0, None
    while i < len(command):
        ch = command[i]
        if quote == "'":
            if ch == "'":
                quote = None
        elif ch == '\\':
            i += 1
        elif ch == "'" and quote is None:
            quote = "'"
        elif ch == '"':
            quote = None if quote == '"' else '"'
        elif ch == '`':
            end = command.find('`', i+1)
            if end < 0:
                raise ValueError('unterminated backtick')
            found.append(command[i+1:end])
            i = end
        elif command.startswith('$(', i):
            depth, j = 1, i+2
            while j < len(command) and depth:
                depth += {'(': 1, ')': -1}.get(command[j], 0)
                j += 1
            if depth:
                raise ValueError('unterminated substitution')
            found.append(command[i+2:j-1])
            i = j-1
        i += 1
    return found


def separate_lines(command):
    """Turn unquoted newlines into ';' so each line is its own command."""
    out, quote, i = [], None, 0
    while i < len(command):
        ch = command[i]
        if ch == '\\' and quote != "'" and i+1 < len(command):
            out.append(command[i:i+2])
            i += 2
            continue
        if ch == '#' and quote is None and (i == 0 or command[i-1] in ' \t\n;&|('):
            while i < len(command) and command[i] != '\n':
                i += 1  # a comment runs to the end of the line
            continue
        if ch in '\'"' and quote in (None, ch):
            quote = None if quote else ch
        out.append(' ; ' if ch == '\n' and quote is None else ch)
        i += 1
    return ''.join(out)


def segments(command):
    lexer = shlex.shlex(separate_lines(mask_substitutions(command)), posix=True, punctuation_chars=PUNCT)
    lexer.whitespace_split = True
    lexer.commenters = ''  # Fix#12 is a word; a real comment only hides text after it
    current = []
    for token in lexer:
        if token and set(token) <= set(PUNCT):
            if current:
                yield current
            current = []
        else:
            current.append(token)
    if current:
        yield current


def split_string(words):
    """GNU `env -S S` / `--split-string=S` runs S split into words; return (S, rest) or None.

    words are env's arguments. Options end at the first operand; -u/-C take a value.
    """
    i = 0
    while i < len(words):
        word = words[i]
        if word == '--' or not word.startswith('-') or word == '-':
            return None
        if word.startswith('--'):
            name, eq, value = word.partition('=')
            if name == '--split-string':
                return (value, words[i+1:]) if eq else ((words[i+1] if i+1 < len(words) else ''), words[i+2:])
            i += 2 if name in ('--unset', '--chdir') and not eq else 1
            continue
        for j, ch in enumerate(word[1:], 1):
            if ch in 'SuC':
                attached = word[j+1:]
                if ch == 'S':
                    return (attached, words[i+1:]) if attached else ((words[i+1] if i+1 < len(words) else ''),
                                                                    words[i+2:])
                i += 0 if attached else 1  # -u NAME / -C DIR
                break
        i += 1
    return None


def unwrap(words):
    while words:
        head = Path(words[0]).name
        if head in KEYWORDS or re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', words[0]):
            words = words[1:]
        elif head in WRAPPERS:
            split = split_string(words[1:]) if head == 'env' else None
            if split is not None:
                if any(c in split[0] for c in '$\\`') or 'SUBST' in split[0]:
                    raise ValueError('env -S expands variables and escapes')  # cannot read it statically
                return unwrap(shlex.split(split[0]) + split[1])
            words = words[1:]
            while words and (words[0].startswith('-') or re.fullmatch(r'[0-9.]+[smhd]?', words[0]) or
                             re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', words[0])):
                words = words[1:]
        else:
            return words
    return words


def shell_script(words):
    """The -c script of a shell call (-c, -lc, -ec ...), or None."""
    skip = False
    for i, word in enumerate(words[1:], 1):
        if skip:
            skip = False
            continue
        if word in SHELL_VALUE_OPTS:
            skip = True
            continue
        if word == '--' or not word[:1] in '-+':
            return None
        if not word.startswith('--') and 'c' in word[1:]:
            return words[i+1] if i+1 < len(words) else ''
    return None


def is_gate(words):
    if not Path(words[0]).name.startswith('python'):
        return False
    rest = [w for w in words[1:] if not w.startswith('-')]
    return bool(rest) and Path(rest[0]).name == 'publication-check.py'


def decide(command, depth=0):
    """Return 'deny', 'ask' or None (no decision)."""
    if depth > 4:
        return 'ask'
    worst = None
    command = command.replace('\\\n', '')  # line continuations join words
    command, docs = heredocs(command)
    for head, body in docs:
        if any(Path(w).name in SHELLS for w in head.replace('|', ' ').split()):
            worst = worse(worst, decide(body, depth+1))
    try:
        for inner in substitutions(command):
            worst = worse(worst, decide(inner, depth+1))
        parts = list(segments(command))
    except ValueError:
        return worse(worst, 'ask' if GH_WORD.search(command + ' ') else None)
    for words in parts:
        try:
            words = unwrap(words)
        except ValueError:
            worst = worse(worst, 'ask')  # env -S text we cannot split statically
            continue
        if not words or is_gate(words):
            continue  # the gate re-checks the gh command after -- itself
        head = Path(words[0]).name
        if head in SHELLS:
            script = shell_script(words)
            if script is not None and 'SUBST' in script:
                worst = worse(worst, 'ask')  # the script is generated at run time
            elif script is not None:
                worst = worse(worst, decide(script, depth+1))
            elif any(GH_WRITE.search(w) for w in words[1:]):
                worst = worse(worst, 'ask')
            if '<<<' in words and words.index('<<<')+1 < len(words):
                worst = worse(worst, decide(words[words.index('<<<')+1], depth+1))
            continue
        if head in OPAQUE and (any(Path(w).name == 'gh' for w in words) or
                               any(GH_WRITE.search(w) for w in words)):
            worst = worse(worst, 'ask')
            continue
        if head == 'gh':
            try:
                if classify(words) is not None:
                    return 'deny'
            except Blocked:
                return 'deny'
            continue
        # gh behind an unknown wrapper or option value (sudo -u u gh, find -exec gh).
        for i, word in enumerate(words[1:], 1):
            if Path(word).name == 'gh':
                try:
                    unclear = classify(words[i:]) is not None
                except Blocked:
                    unclear = True
                if unclear:
                    worst = worse(worst, 'ask')
    return worst


def main():
    try:
        data = json.load(sys.stdin)
        result = decide(data.get('tool_input', {}).get('command', '')) if data.get('tool_name') == 'Bash' else None
    except Exception:  # noqa: BLE001 - D10: fail toward a prompt, never silently open
        result = 'ask'
    if result:
        print(json.dumps({'hookSpecificOutput': {
            'hookEventName': 'PreToolUse', 'permissionDecision': result,
            'permissionDecisionReason': REASON + ('. Command form not recognised; confirm it.'
                                                  if result == 'ask' else
                                                  '. See ai-writing-lint and github-issue-creation.')}}))


if __name__ == '__main__':
    main()
