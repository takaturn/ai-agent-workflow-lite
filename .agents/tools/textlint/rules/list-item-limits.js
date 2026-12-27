// Issue #141: a list item has at most 40 characters and a list at most 8 items.
// textlint-check.py loads this file with --rulesdir. It needs no package.
'use strict';

const MAX_CHARS = 40;
const MAX_ITEMS = 8;

// Characters of an item's own text: Str and inline Code. Link targets, code
// blocks and nested lists (checked on their own) are left out.
function count(node) {
    if (node.type === 'Str' || node.type === 'Code') {
        return Array.from(String(node.value).replace(/\n/g, '')).length;
    }
    if (node.type === 'List' || !Array.isArray(node.children)) {
        return 0;
    }
    return node.children.reduce((sum, child) => sum + count(child), 0);
}

module.exports = (context) => {
    const { Syntax, RuleError, report } = context;
    return {
        [Syntax.List](node) {
            if (node.children.length > MAX_ITEMS) {
                report(node, new RuleError(`箇条書きの項目が${node.children.length}個あります（${MAX_ITEMS}個まで）。`));
            }
        },
        [Syntax.ListItem](node) {
            const chars = node.children.reduce((sum, child) => sum + count(child), 0);
            if (chars > MAX_CHARS) {
                report(node, new RuleError(`箇条書きの1項目が${chars}字あります（${MAX_CHARS}字まで）。`));
            }
        },
    };
};
