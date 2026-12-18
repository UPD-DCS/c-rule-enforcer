from __future__ import annotations

import re
from typing import Any, Generator, TYPE_CHECKING
from dataclasses import dataclass

if TYPE_CHECKING:
    from tree_sitter import Node, Tree


@dataclass
class Rules:
    require_includes: list[str] | None
    """
    allow_includes = None: All includes allowed
    allow_includes = []: No includes allowed (except required_includes)
    """
    allow_includes: list[str] | None
    require_functions: list[str] | None
    """
    disallow:
    - main
    - assignment (includes ++ and --)
    - reassignment (includes ++ and --)
    - loops
    - if_statements (includes loops)
    - helper_functions
    - printing
    - direct_recursion
    - arrays (excludes int *arr = {1, 2, 3})
    - nonnumeric_defines
    - function_pointers
    - atypical_control_flow
    - braceless_blocks
    - asm
    """
    disallow: list[str] | None
    disallow_symbols: list[str] | None
    limit_source_bytes: int | None
    # Must be at least size of `require_functions`
    limit_defined_functions: int | None
    enforce_c_naming: bool | dict[str, str | None] | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]):
        def list_or_none(value: Any):
            return list(value) if value is not None else None

        naming = d.get('enforce_c_naming')
        resolve_naming_styles(naming)
        return cls(
            require_includes=list_or_none(d.get('require_includes', None)),
            allow_includes=list_or_none(d.get('allow_includes', None)),
            require_functions=list_or_none(d.get('require_functions', None)),
            disallow=list_or_none(d.get('disallow', None)),
            disallow_symbols=list_or_none(d.get('disallow_symbols', None)),
            limit_source_bytes=d.get('limit_source_bytes', None),
            limit_defined_functions=d.get('limit_defined_functions', None),
            enforce_c_naming=naming.copy() if isinstance(naming, dict) else naming,
        )


ENFORCER_ERROR_TEMPLATE = """
Your submission was rejected because of the following:

{errors}

Please try again.
"""


class RuleViolation(str):
    """A diagnostic string with an optional one-based submission line."""

    lineno: int | None

    def __new__(cls, message: str, lineno: int | None = None):
        violation = super().__new__(cls, message)
        violation.lineno = lineno
        return violation


def get_rule_violations_str(src: bytes, rules: Rules) -> str | None:
    # Collect locations before deduplicating strings; equality intentionally
    # remains compatible with the existing string-based helper APIs.
    locations: dict[str, set[int]] = {}
    for violation in get_rule_violations(src, rules):
        lines = locations.setdefault(str(violation), set())
        if isinstance(violation, RuleViolation) and violation.lineno is not None:
            lines.add(violation.lineno)

    if locations:
        violations = []
        for message, lines in sorted(locations.items()):
            if lines:
                label = 'line' if len(lines) == 1 else 'lines'
                message += f' ({label} {", ".join(map(str, sorted(lines)))})'
            violations.append(f'* {message}')
        return ENFORCER_ERROR_TEMPLATE.format(errors='\n'.join(violations))


def get_rule_violations(src: bytes, rules: Rules) -> Generator[str, None, None]:
    import tree_sitter_c as tsc
    from tree_sitter import Language, Parser

    naming = resolve_naming_styles(rules.enforce_c_naming)
    C_LANGUAGE = Language(tsc.language())
    parser = Parser(C_LANGUAGE)
    tree = parser.parse(src)

    # TODO: Make into rule (temporary default behavior)
    yield from handle_disallow_dunders(tree, src)

    if naming:
        yield from handle_naming(tree, src, naming)

    if rules.require_functions:
        yield from handle_require_functions(tree, src, rules.require_functions)

    if rules.disallow:
        yield from handle_disallow(src, tree, rules.disallow, rules.require_functions)

    if rules.disallow_symbols:
        yield from handle_disallow_symbols(tree, src, rules.disallow_symbols)

    # Must do handling for falsy 0
    if rules.limit_source_bytes is not None:
        yield from handle_limit_source_bytes(src, rules.limit_source_bytes)

    # Must do handling for falsy 0
    if rules.limit_defined_functions is not None:
        if rules.require_functions is not None:
            assert rules.limit_defined_functions >= len(
                rules.require_functions), \
                f'Setup error: `limit_defined_functions` ({rules.limit_defined_functions}) must be greater than or equal to `len(rules.require_functions)` ({len(rules.require_functions)})'

        yield from handle_limit_defined_functions(tree, rules.limit_defined_functions)

    if rules.require_includes:
        yield from handle_require_includes(tree, src, rules.require_includes)

    # None means allow all; [] means allow none
    if rules.allow_includes is not None:
        yield from handle_allow_includes(tree, src, rules.allow_includes, rules.require_includes or [])


def get_unique_rule_violations(src: bytes, rules: Rules) -> set[str]:
    return {*get_rule_violations(src, rules)}


NAMING_PATTERNS = {
    'snake_case': re.compile(r'[a-z][a-z0-9]*(?:_[a-z0-9]+)*'),
    'PascalCase': re.compile(r'[A-Z][A-Za-z0-9]*'),
    'camelCase': re.compile(r'[a-z][A-Za-z0-9]*'),
    'UPPER_SNAKE_CASE': re.compile(r'[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*'),
}
DEFAULT_NAMING_STYLES = {
    'functions': 'snake_case',
    'variables': 'snake_case',
    'parameters': 'snake_case',
    'struct_tags': 'snake_case',
    'union_tags': 'snake_case',
    'enum_tags': 'snake_case',
    'typedefs': 'snake_case',
    'members': 'snake_case',
    'enumerators': 'UPPER_SNAKE_CASE',
    'macros': 'UPPER_SNAKE_CASE',
}
DECLARATION_CATEGORIES = {
    'function_definition': 'functions',
    'declaration': 'variables',
    'parameter_declaration': 'parameters',
    'type_definition': 'typedefs',
    'field_declaration': 'members',
}
TAG_CATEGORIES = {
    'struct_specifier': 'struct_tags',
    'union_specifier': 'union_tags',
    'enum_specifier': 'enum_tags',
}
NAMED_CATEGORIES = {
    'enumerator': 'enumerators',
    'preproc_def': 'macros',
    'preproc_function_def': 'macros',
}
NAMING_LABELS = {
    'functions': 'function',
    'variables': 'variable',
    'parameters': 'parameter',
    'struct_tags': 'struct tag',
    'union_tags': 'union tag',
    'enum_tags': 'enum tag',
    'typedefs': 'typedef',
    'members': 'member',
    'enumerators': 'enumerator',
    'macros': 'macro',
}


def resolve_naming_styles(value: object) -> dict[str, str]:
    """Validate the naming option and return the enabled categories and styles."""
    if value is None or value is False:
        return {}
    styles = DEFAULT_NAMING_STYLES.copy()
    if value is True:
        return styles
    if not isinstance(value, dict):
        raise ValueError('enforce_c_naming must be a boolean or a mapping of categories to styles')
    for category, style in value.items():
        if category not in styles:
            raise ValueError(f'enforce_c_naming has unknown category {category!r}')
        if style is None:
            del styles[category]
        elif isinstance(style, str) and style in NAMING_PATTERNS:
            styles[category] = style
        else:
            choices = ', '.join(NAMING_PATTERNS)
            raise ValueError(f'enforce_c_naming.{category} must be one of {choices}, or null')
    return styles


def declarator_name(node: Node) -> tuple[Node | None, bool]:
    """Find the name and whether the operator nearest it declares a function."""
    is_function = False
    while node.type not in {'identifier', 'type_identifier', 'field_identifier'}:
        inner = node.child_by_field_name('declarator')
        if node.type in {'parenthesized_declarator', 'attributed_declarator'}:
            if inner is None:
                inner = next((child for child in node.named_children if not child.is_extra), None)
        elif node.type != 'init_declarator':
            # Parentheses, attributes and initializers do not change the declared type.
            is_function = node.type == 'function_declarator'
        if inner is None:
            return None, False
        node = inner
    return node, is_function


def naming_declarations(tree: Tree) -> Generator[tuple[str, Node], None, None]:
    pending = [tree.root_node]
    while pending:
        node = pending.pop()
        if category := DECLARATION_CATEGORIES.get(node.type):
            for declarator in node.children_by_field_name('declarator'):
                name, is_function = declarator_name(declarator)
                if name is not None:
                    yield 'functions' if category == 'variables' and is_function else category, name
        elif category := TAG_CATEGORIES.get(node.type):
            # A definition has a body. In this grammar a standalone forward declaration
            # has its semicolon as a sibling; tag references inside other types do not.
            sibling = node.next_sibling
            while sibling is not None and sibling.is_extra:
                sibling = sibling.next_sibling
            if node.child_by_field_name('body') is not None or (sibling is not None and sibling.type == ';'):
                if (name := node.child_by_field_name('name')) is not None:
                    yield category, name
        elif category := NAMED_CATEGORIES.get(node.type):
            if (name := node.child_by_field_name('name')) is not None:
                yield category, name
        pending.extend(reversed(node.named_children))


def handle_naming(tree: Tree, src: bytes, styles: dict[str, str]) -> Generator[str, None, None]:
    for category, node in naming_declarations(tree):
        if node.is_missing or category not in styles:
            continue
        name = src[node.start_byte:node.end_byte].decode('utf8')
        style = styles[category]
        if not NAMING_PATTERNS[style].fullmatch(name):
            line = node.start_point.row + 1
            yield f'C {NAMING_LABELS[category]} name `{name}` should use {style}. (line {line})'


def handle_disallow(src: bytes, tree: Tree, disallowed: list[str],
                    required_functions: list[str] | None) -> Generator[str, None, None]:
    if 'main' in disallowed:
        yield from handle_disallow_main(tree, src)

    if 'assignment' in disallowed:
        yield from handle_disallow_assignment(tree)

    if 'reassignment' in disallowed:
        yield from handle_disallow_reassignment(tree)

    if 'loops' in disallowed:
        yield from handle_disallow_loops(tree)

    if 'if_statements' in disallowed:
        yield from handle_disallow_if_statements(tree)

    if 'helper_functions' in disallowed:
        yield from handle_disallow_helper_functions(tree, src, required_functions)

    if 'printing' in disallowed:
        yield from handle_disallow_printing(tree, src)

    if 'direct_recursion' in disallowed:
        yield from handle_disallow_direct_recursion(tree, src)

    if 'arrays' in disallowed:
        yield from handle_disallow_arrays(tree)

    if 'nonnumeric_defines' in disallowed:
        yield from handle_disallow_nonnumeric_defines(tree, src)

    if 'atypical_control_flow' in disallowed:
        yield from handle_disallow_atypical_control_flow(tree, src)

    if 'braceless_blocks' in disallowed:
        yield from handle_disallow_braceless_blocks(tree)

    if 'asm' in disallowed:
        yield from handle_disallow_asm(tree)

    # TODO
    if 'function_pointers' in disallowed:
        ...


def handle_disallow_main(tree: Tree, src: bytes) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'function_declarator':
            for child in node.children:
                if child.type == 'identifier':
                    identifier = src[child.start_byte:child.end_byte]

                    # Sourced checked is unmangled version; main has no UUID suffix
                    if identifier == b'main':
                        yield RuleViolation('Including a `main` function is disallowed.', node.start_point.row + 1)
                        break
        else:
            for child in node.children:
                yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_assignment(tree: Tree) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type in {'init_declarator', 'assignment_expression', '++', '--'}:
            yield RuleViolation(
                'Assignment statements, incrementing, and decrementing are disallowed.',
                node.start_point.row + 1,
            )

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_reassignment(tree: Tree) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type in {'assignment_expression', '++', '--'}:
            yield RuleViolation(
                'Reassignment, incrementing, and decrementing are disallowed.',
                node.start_point.row + 1,
            )

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_loops(tree: Tree) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type in {'for_statement', 'while_statement', 'do_statement'}:
            yield RuleViolation('Loops are disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_if_statements(tree: Tree) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type in {'if_statement', 'for_statement', 'while_statement', 'do_statement'}:
            yield RuleViolation('`if` statements and loops are disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_helper_functions(tree: Tree,
                                     src: bytes,
                                     required_functions: list[str] | None) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'function_declarator':
            for child in node.children:
                if child.type == 'identifier':
                    identifier = src[child.start_byte:child.end_byte]

                    if required_functions is None or identifier.decode('utf8') not in required_functions:
                        yield RuleViolation('Helper functions are disallowed.', node.start_point.row + 1)
                        break
        else:
            for child in node.children:
                yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_printing(tree: Tree, src: bytes) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'call_expression':
            for child in node.children:
                if child.type == 'identifier':
                    identifier = src[child.start_byte:child.end_byte]

                    if identifier in {
                            b'printf',
                            b'vprintf',
                            b'fprintf',
                            b'vfprintf',
                            b'fputc',
                            b'putc',
                    }:
                        yield RuleViolation('Printing is disallowed.', node.start_point.row + 1)
                        break
        else:
            for child in node.children:
                yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_direct_recursion(tree: Tree, src: bytes) -> Generator[str, None, None]:
    def recurse_on_node(node: Node,
                        inside_function: bytes | None) -> Generator[str, None, None]:
        # `function_definition` node also contains body
        if node.type == 'function_definition':
            for child in node.children:
                if child.type == 'function_declarator':
                    for grandchild in child.children:
                        if grandchild.type == 'identifier':
                            inside_function = src[grandchild.start_byte:grandchild.end_byte]

        elif node.type == 'call_expression':
            for child in node.children:
                if child.type == 'identifier':
                    called_function = src[child.start_byte:child.end_byte]

                    if called_function == inside_function:
                        yield RuleViolation('Direct recursion is not allowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child, inside_function)

    yield from recurse_on_node(tree.root_node, None)


def handle_disallow_dunders(tree: Tree, src: bytes) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'identifier':
            symbol = src[node.start_byte:node.end_byte]

            if (s := symbol.decode('utf8')).startswith('__'):
                yield RuleViolation(f'`{s}` is disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_symbols(tree: Tree, src: bytes,
                            disallowed_symbols: list[str]) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'identifier':
            symbol = src[node.start_byte:node.end_byte]

            if (s := symbol.decode('utf8')) in disallowed_symbols:
                yield RuleViolation(f'`{s}` is disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_limit_source_bytes(src: bytes, limit: int):
    if len(src) > limit:
        yield f'Source code is too long; must be at most {limit} bytes.'


def handle_limit_defined_functions(tree: Tree, limit: int) -> Generator[str, None, None]:
    total = 0

    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        nonlocal total

        if node.type == 'function_definition':
            total += 1

            if total > limit:
                yield f'Too many defined functions; at most {limit} function{"" if limit == 1 else "s"} can be defined.'

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_arrays(tree: Tree) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'array_declarator':
            yield RuleViolation('Array declarations are disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_nonnumeric_defines(tree: Tree, src: bytes) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'preproc_function_def':
            yield RuleViolation(
                '`define` preprocessor directives for nonnumeric values are disallowed.',
                node.start_point.row + 1,
            )

        elif node.type == 'preproc_arg':
            value = src[node.start_byte:node.end_byte]

            if not re.match(r'(\+|-)?\d+(\.\d*)?', value.decode('utf8')):
                yield RuleViolation(
                    '`define` preprocessor directives for nonnumeric values are disallowed.',
                    node.start_point.row + 1,
                )

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_require_includes(tree: Tree, src: bytes,
                            required_includes: list[str]) -> Generator[str, None, None]:
    includes_left = set(required_includes)

    def recurse_on_node(node: Node):
        nonlocal includes_left

        if node.type == 'system_lib_string':
            identifier = src[node.start_byte:node.end_byte].replace(
                b"<", b"").replace(b">", b"")

            if (s := identifier.decode('utf8')) in includes_left:
                includes_left.remove(s)

        elif node.type == 'preproc_include':
            for child in node.children:
                if child.type == 'string_literal':
                    for grandchild in child.children:
                        if grandchild.type == 'string_content':
                            identifier = src[grandchild.start_byte:grandchild.end_byte]

                            if (s := identifier.decode('utf8')) in includes_left:
                                includes_left.remove(s)

        for child in node.children:
            recurse_on_node(child)

    recurse_on_node(tree.root_node)

    if includes_left:
        yield f'Must include: {", ".join(includes_left)}'


def handle_allow_includes(tree: Tree, src: bytes, allowed_includes: list[str],
                          required_includes: list[str]) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'system_lib_string':
            identifier = src[node.start_byte:node.end_byte].replace(
                b"<", b"").replace(b">", b"")

            s = identifier.decode('utf8')
            if s not in allowed_includes and s not in required_includes:
                yield RuleViolation(f'Including {s} is disallowed.', node.start_point.row + 1)

        elif node.type == 'preproc_include':
            for child in node.children:
                if child.type == 'string_literal':
                    for grandchild in child.children:
                        if grandchild.type == 'string_content':
                            identifier = src[grandchild.start_byte:grandchild.end_byte]

                            s = identifier.decode('utf8')
                            if s not in allowed_includes and s not in required_includes:
                                yield RuleViolation(f'Including {s} is disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_atypical_control_flow(tree: Tree, src: bytes) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'goto_statement':
            yield RuleViolation('`goto` is disallowed.', node.start_point.row + 1)

        if node.type == 'call_expression':
            for child in node.children:
                if child.type == 'identifier':
                    identifier = src[child.start_byte:child.end_byte]

                    if identifier == b'longjmp':
                        yield RuleViolation('`longjmp` is disallowed.', node.start_point.row + 1)
                        break

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_disallow_braceless_blocks(tree: Tree) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type in {
                'if_statement',
                'while_statement',
                'do_statement',
                'for_statement',
        }:
            if not [child for child in node.children if child.type == 'compound_statement']:
                yield RuleViolation('Blocks without enclosing braces are disallowed.', node.start_point.row + 1)

        # Special handling of `else` due to `else if` case
        if node.type == 'else_clause':
            if not [child for child in node.children if child.type in {
                'compound_statement',
                'if_statement',
            }]:
                yield RuleViolation('Blocks without enclosing braces are disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def handle_require_functions(tree: Tree, src: bytes,
                             required_functions: list[str] | None) -> Generator[str, None, None]:
    if required_functions is None:
        return

    functions_left = set(required_functions)

    def recurse_on_node(node: Node):
        if node.type == 'function_declarator':
            for child in node.children:
                if child.type == 'identifier':
                    identifier = src[child.start_byte:child.end_byte].decode(
                        'utf8')
                    if identifier in functions_left:
                        functions_left.remove(identifier)
        else:
            for child in node.children:
                recurse_on_node(child)

    recurse_on_node(tree.root_node)

    for function_name in set(required_functions):
        if function_name in functions_left:
            yield f'The function `{function_name}` must be defined.'


def handle_disallow_asm(tree: Tree) -> Generator[str, None, None]:
    def recurse_on_node(node: Node) -> Generator[str, None, None]:
        if node.type == 'gnu_asm_expression':
            yield RuleViolation('`asm` is disallowed.', node.start_point.row + 1)

        for child in node.children:
            yield from recurse_on_node(child)

    yield from recurse_on_node(tree.root_node)


def main():
    with open('test.c', 'rb') as f:
        src = f.read()

    rules = Rules.from_dict({})

    if msg := get_rule_violations_str(src, rules):
        print(msg)
        # raise CompileError(msg)


if __name__ == '__main__':
    main()
