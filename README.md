# C rule enforcer

Run static checks on submitted C source with `Rules.from_dict` and
`get_unique_rule_violations`.

## Naming conventions

Use `enforce_c_naming: true` to enable declaration naming checks. Omit the
option or set it to `false` or `null` to disable them. A mapping starts with
the defaults and overrides selected categories. Set a category to `null`
to skip its check.

```yaml
enforce_c_naming:
  struct_tags: PascalCase
  typedefs: snake_case
  members: null
```

| Categories | Default |
| --- | --- |
| `functions`, `variables`, `parameters` | `snake_case` |
| `struct_tags`, `union_tags`, `enum_tags`, `typedefs`, `members` | `snake_case` |
| `enumerators`, `macros` | `UPPER_SNAKE_CASE` |

Each category accepts `snake_case`, `camelCase`, `PascalCase` or
`UPPER_SNAKE_CASE`. The check reports declaration lines, including function
prototypes, tag definitions and standalone forward declarations, and macro
definitions. It checks the submitted source text directly. Calls, member
accesses, and references to existing tags can use APIs with other conventions.
Headers and macro expansions are outside the parser input. Keep explicitly
declared names consistent with any interfaces required by the problem.
