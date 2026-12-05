"""Which gh commands publish body text, and where that text comes from (Issue #106).

The table is derived from `gh <cmd> --help` (gh 2.x, 2026-11-29). Both
publication-check.py prepare/publish (D1/D3) and publish-route-hook.py (D4/D9)
use this module, so the two cannot disagree about what carries a body.
"""
import re
from pathlib import Path

# (group, subcommand) -> flags whose value is inline body text (blocked: D5 needs a file)
INLINE = {
    ('issue', 'create'): {'-b', '--body'}, ('issue', 'edit'): {'-b', '--body'},
    ('issue', 'comment'): {'-b', '--body'}, ('issue', 'close'): {'-c', '--comment'},
    ('issue', 'reopen'): {'-c', '--comment'},
    ('pr', 'create'): {'-b', '--body'}, ('pr', 'edit'): {'-b', '--body'},
    ('pr', 'comment'): {'-b', '--body'}, ('pr', 'review'): {'-b', '--body'},
    ('pr', 'close'): {'-c', '--comment'}, ('pr', 'reopen'): {'-c', '--comment'},
}
# `gh issue new` and `gh pr new` are aliases of create (`--help` lists them).
ALIASES = {'new': 'create'}
FILE = {'-F', '--body-file'}
# Body text the gate cannot read: editor, browser, template, commit fill, recover.
INDIRECT = {'-e', '--editor', '-w', '--web', '-T', '--template', '-f', '--fill', '--fill-first',
            '--fill-verbose', '--recover'}
GLOBAL_WITH_VALUE = {'-R', '--repo'}
# Without a body flag gh prompts for the text on a terminal (`--help`, and the
# non-interactive errors of gh 2.89), so the typed text would skip the gate.
REVIEW_TYPE = {'-a', '--approve', '-r', '--request-changes', '-c', '--comment'}
API_FIELD = {'-f', '--raw-field', '-F', '--field'}
# Compared with all whitespace removed, so the multi-line form in Skills passes.
ALLOWED_GRAPHQL = ('mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{idisResolved}}}',)
GH_WORD = re.compile(r'(^|[\s;&|(`$])gh(\s|$)')


class Blocked(Exception):
    """The command publishes text in a form the gate cannot check (fixed text only)."""


def split_flag(token):
    if token.startswith('--') and '=' in token:
        return tuple(token.split('=', 1))
    if len(token) > 2 and token[0] == '-' and token[1] != '-':
        return token[:2], token[2:]  # -bTEXT, -Fbody.md, -XPOST
    return token, None


def positionals(argv):
    words, i = [], 1
    while i < len(argv):
        flag, attached = split_flag(argv[i])
        if flag in GLOBAL_WITH_VALUE:
            i += 1 if attached is not None else 2
            continue
        if argv[i].startswith('-'):
            break
        words.append(argv[i])
        i += 1
    return words


def flag_values(argv):
    """Yield (flag, value); value is the next token for a separated flag (may be None)."""
    for i, token in enumerate(argv):
        if not token.startswith('-') or token == '-':
            continue
        flag, attached = split_flag(token)
        yield flag, attached if attached is not None else (argv[i+1] if i+1 < len(argv) else None)


def body_key(key):
    return key.endswith('body') or '[body]' in key


def mentions_gh(argv):
    """gh as a program: a bare gh word, or a gh command inside a script argument.

    git never runs an argument as a program, so `git push gh <refspec>` names a remote.
    """
    bare = Path(argv[0]).name != 'git'
    return any((bare and Path(token).name == 'gh') or (token.strip() != 'gh' and GH_WORD.search(token))
               for token in argv)


def prompts_for_body(key, flags):
    """True when gh would ask for the body on a terminal because no body flag was given."""
    if key[1] == 'create':
        return True
    if key[1] == 'comment':
        return '--delete-last' not in flags  # deletion only asks for a confirmation
    if key[1] == 'edit':
        return not flags - GLOBAL_WITH_VALUE  # no field flag: gh asks which fields to edit
    if key == ('pr', 'review'):
        return not flags & REVIEW_TYPE
    return False  # close and reopen never ask for a comment


def classify(argv):
    """Return None when argv publishes no body, else the list of body files to lint.

    Raises Blocked when argv publishes text that cannot be read from a file, or
    when a gh call is hidden behind another program (env gh, bash -c 'gh ...').
    """
    if not argv:
        return None
    if Path(argv[0]).name != 'gh':
        if mentions_gh(argv):
            raise Blocked('the publication command must start with gh; do not wrap it')
        return None
    words = positionals(argv)
    if words[:1] == ['api']:
        return classify_api(argv)
    key = (words[0], ALIASES.get(words[1], words[1])) if len(words) >= 2 else None
    if key not in INLINE:
        return None
    files, flags = [], set()
    for flag, value in flag_values(argv):
        flags.add(flag)
        if key == ('pr', 'review') and flag in ('-c', '--comment'):
            continue  # review type, not text
        if flag in INLINE[key]:
            raise Blocked('inline body text; write it to a file and pass --body-file')
        if flag in FILE:
            if value in (None, '-'):
                raise Blocked('body from standard input cannot be checked')
            files.append(value)
        elif flag in INDIRECT:
            raise Blocked('editor, browser, template, --fill or --recover body cannot be checked')
    if not files and not flags & {'-h', '--help'} and prompts_for_body(key, flags):
        raise Blocked('gh prompts for a body that is not given; write it to a file and pass --body-file')
    return files or None


def classify_api(argv):
    files, texty = [], False
    for flag, value in flag_values(argv):
        if flag == '--input':
            raise Blocked('gh api --input cannot be checked; use -F body=@<file>')
        if flag not in API_FIELD or value is None or '=' not in value:
            continue
        name, content = value.split('=', 1)
        if name == 'query':
            if content.startswith('@'):
                raise Blocked('GraphQL query from a file cannot be checked')
            if 'mutation' in content and re.sub(r'\s', '', content) not in ALLOWED_GRAPHQL:
                raise Blocked('GraphQL mutation other than resolveReviewThread cannot be checked')
            continue
        if not body_key(name):
            continue
        texty = True
        if flag in ('-F', '--field') and content.startswith('@'):
            if content == '@-':
                raise Blocked('body from standard input cannot be checked')
            files.append(content[1:])
        else:
            raise Blocked('inline body field; use -F body=@<file>')
    return files if texty else None
