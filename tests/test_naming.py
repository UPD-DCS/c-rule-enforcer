import pytest

from c_rule_enforcer import Rules, get_unique_rule_violations


def violations(source, naming):
    return get_unique_rule_violations(source, Rules.from_dict({'enforce_c_naming': naming}))


@pytest.mark.parametrize('naming', [None, False])
def test_naming_is_opt_in(naming):
    source = b'int BadName;'
    assert not get_unique_rule_violations(source, Rules.from_dict({}))
    assert not violations(source, naming)


def test_defaults_and_read_only_names():
    source = b"""
#define MAX_SIZE 8
#define NEXT_ITEM(x) ((x) + 1)
typedef struct node {
    int item_count;
} node_t;
struct next_node;
enum color { RED, DEEP_BLUE };
union input { int data; };
struct ExternalTag *external;
int do_work(struct ExternalTag *item, int values[MAX_SIZE]) {
    node_t node = {.item_count = ExternalFunction(values[0])};
    return node.item_count + item->externalField + THIRD_PARTY;
}
"""
    assert not violations(source, True)


def test_default_violations_include_categories_and_source_lines():
    source = b"""#define badMacro 1
#define badCallable(x) (x)
struct BadTag { int badField; };
union BadUnion { int ok; };
enum BadEnum { badItem };
typedef int badAlias;
int *badFunction(int badParam);
int ok, badVar = 0;
struct ForwardTag /* comment */;
"""
    assert violations(source, True) == {
        f'C {category} name `{name}` should use {style}. (line {line})'
        for line, category, name, style in [
            (1, 'macro', 'badMacro', 'UPPER_SNAKE_CASE'),
            (2, 'macro', 'badCallable', 'UPPER_SNAKE_CASE'),
            (3, 'struct tag', 'BadTag', 'snake_case'),
            (3, 'member', 'badField', 'snake_case'),
            (4, 'union tag', 'BadUnion', 'snake_case'),
            (5, 'enum tag', 'BadEnum', 'snake_case'),
            (5, 'enumerator', 'badItem', 'UPPER_SNAKE_CASE'),
            (6, 'typedef', 'badAlias', 'snake_case'),
            (7, 'function', 'badFunction', 'snake_case'),
            (7, 'parameter', 'badParam', 'snake_case'),
            (8, 'variable', 'badVar', 'snake_case'),
            (9, 'struct tag', 'ForwardTag', 'snake_case'),
        ]
    }


def test_declarators_classify_functions_and_pointers_by_their_nearest_operator():
    source = b"""
int *make_item(int count) { return external(count); }
int (parse_item)(int count);
int (*get_callback(int arg))(void);
int (*callbackPtr)(void);
int (*arrayPtr)[4];
int use_callback(int (*callbackParam)(void));
typedef int (*CallbackType)(void);
struct sample { int (*callbackMember)(void); unsigned : 2; };
"""
    styles = {'variables': 'camelCase', 'parameters': 'camelCase',
              'typedefs': 'PascalCase', 'members': 'camelCase'}
    assert not violations(source, styles)
    assert {message.split('`')[1] for message in violations(source, True)} == {
        'callbackPtr', 'arrayPtr', 'callbackParam', 'CallbackType', 'callbackMember',
    }


def test_independent_type_styles_and_disabled_categories():
    source = b"""
struct LinkedNode { int itemCount; };
typedef struct LinkedNode LinkedNode;
union int_or_float { int badField; };
enum kind { FIRST_KIND };
"""
    config = {'struct_tags': 'PascalCase', 'typedefs': 'PascalCase', 'members': None}
    assert not violations(source, config)
    assert violations(b'struct linked_node;', config) == {
        'C struct tag name `linked_node` should use PascalCase. (line 1)',
    }
    assert violations(b'int otherName;', config) == {
        'C variable name `otherName` should use snake_case. (line 1)',
    }
    assert violations(source, {}) == violations(source, True)


@pytest.mark.parametrize('naming, error', [
    (1, 'must be a boolean or a mapping'),
    ('snake_case', 'must be a boolean or a mapping'),
    ([], 'must be a boolean or a mapping'),
    ({'structs': 'snake_case'}, 'unknown category'),
    ({'struct_tags': 'MixedCase'}, 'enforce_c_naming.struct_tags'),
    ({'struct_tags': ['snake_case']}, 'enforce_c_naming.struct_tags'),
    ({'variables': False}, 'enforce_c_naming.variables'),
])
def test_invalid_config(naming, error):
    with pytest.raises(ValueError, match=error):
        Rules.from_dict({'enforce_c_naming': naming})
