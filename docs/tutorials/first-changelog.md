# Generate your first changelog

In this tutorial you build a small repository, write conventional commits, and generate its changelog. You will see how commit types, scopes, and tags shape the output.

You need foxy-project installed. [Install it](../../README.md#install) if you have not.

## 1. Create the repository

Create a repository with four conventional commits. Tag the third commit with a bare semantic version.

```console
git init changelog-demo
cd changelog-demo
git commit --allow-empty -m "feat: add the project"
git commit --allow-empty -m "fix(mail): correct the sender"
git commit --allow-empty -m "chore: tune the build"
git tag 0.1.0
git commit --allow-empty -m "feat: add the export"
```

Use bare semantic versions for your tags. The default tag pattern does not match a tag with a `v` prefix. If your project tags with `v1.2.3`, set `tag_prefix = "v"` in your [configuration](../reference/configuration.md).

## 2. Initialize the project

Run the init command and press Enter at the prompt.

```console
foxy-project init
```

Foxy-project prints the resolved values and asks `Write <root>/foxy-project.toml? [Y/n]`. Pressing Enter writes the file with the default title `changelog-demo`, which comes from the repository folder name.

## 3. Generate the changelog

Run the changelog command and include the changes committed after the last tag.

```console
foxy-project changelog --unreleased
```

Foxy-project writes `CHANGELOG.md` to the repository root. The `--unreleased` flag adds a section for the changes that follow the last tag. Without the flag, those changes stay out of the file.

## 4. Read the result

`CHANGELOG.md` now holds two sections. The `0.1.0` section groups the three tagged commits by type. The `Unreleased` section holds the commit that follows the tag.

```markdown
# changelog-demo

## Unreleased

### New features 🚀

* add the export

## 0.1.0

### New features 🚀

* add the project

### Fixes 🐞

* **mail**: correct the sender

### Others 🔨

* tune the build
```

The title `changelog-demo` comes from `foxy-project.toml`, which the init step wrote. The scope `mail` appears in bold next to the fix. Each section carries the generation date under its title.

## Next steps

- Tag a new release, then regenerate the changelog to see the Unreleased section move into a release section.
- Validate a commit message before you write it: [Validate a commit message](../how-to/validate-commit-messages.md).
- Keep a hand-written changelog below the generated one: [Keep an existing changelog](../how-to/keep-existing-changelog.md).
