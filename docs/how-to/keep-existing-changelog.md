# Keep an existing changelog

Keep a hand-written changelog below the generated one. Foxy-project adds the generated content above a token and leaves everything below it untouched.

## 1. Add the token

Add this HTML comment to your current `CHANGELOG.md`, at the point where the generated content should end:

```markdown
<!-- foxy-changelog-above -->
```

Anything below the token remains as written.

## 2. Generate as usual

```console
foxy-project changelog
```

The generated changelog is added above the token. Your existing content stays below it.

## When this helps

- You change the tag pattern, for example from semver to calendar, and want to keep the old entries.
- You adopt conventional commits in a project with a hand-written changelog and want to keep the history you wrote by hand.
