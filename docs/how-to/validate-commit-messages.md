# Validate a commit message

Check one commit message against the same parser the changelog generator uses. A message that passes this check parses the same way during changelog generation.

## Check a message

```console
foxy-project check "feat(email/sender): add the sender"
```

```text
Commit message is well formatted.
  type:        feat
  scope:       sender
  variant:     email
  description: add the sender
```

The command exits with code 0 when the message is well formatted and with code 1 otherwise.

A message with an unknown type lists the expected types on stderr:

```text
Commit message is not well formatted:
  - unknown type 'notknown'; expected one of: build, chore, ci, deps, docs, feat, fix, perf, refactor, revert, style, test, tools, version
```

## Message grammar

A message holds a type, an optional parenthesized group, and a description:

```text
type(variant/scope): description
```

The part in parentheses splits on the first slash. The first part is the variant, the second is the scope. `feat(email/sender)` parses to variant `email` and scope `sender`.

## Get machine-readable output

Pass `--json` for a validity flag, the validation problems, and the parsing metadata:

```console
foxy-project check --json "feat(email/sender): add the sender"
```

```json
{
  "valid": true,
  "problems": [],
  "parsing": {
    "matched": true,
    "type": "feat",
    "scope": "sender",
    "variant": "email",
    "description": "add the sender",
    "body": "",
    "footer": ""
  }
}
```

The exit code still decides validity, so the exit code alone is enough to script validation.
