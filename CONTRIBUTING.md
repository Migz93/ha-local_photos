# Contribution guidelines

Contributing to this project should be as easy and transparent as possible, whether it's:

- Reporting a bug
- Discussing the current state of the code
- Submitting a fix
- Proposing new features

## GitHub is used for everything

GitHub is used to host code, to track issues and feature requests, as well as accept pull requests.

Pull requests are the best way to propose changes to the codebase.

1. Fork the repo and create your branch from `main`.
2. Run `script/setup/bootstrap` to install dependencies and pre-commit hooks.
3. If you've changed something, update the documentation.
4. Make sure your code passes all checks (using `script/check` for linting and type checking).
5. Test your contribution.
6. Issue that pull request!

## Pull request titles

Use a [Conventional Commit title](./.agents/instructions/blueprint.commit-message.instructions.md) for your pull request. The `PR title` check validates contributor PR titles.

- `ci: track toolchain updates in separate batches` for changes limited to CI or release automation.
- `chore(deps): bump the GitHub Actions group` for development and CI dependency updates.
- `fix: restore sensor updates after a timeout` for bugs that affect integration users.

GitHub uses the pull request title as the default squash commit subject. Before merging, confirm that the subject uses the validated PR title. Release Please reads commits on `main` and can open a patch release for a `fix:` subject.

## Any contributions you make will be under the MIT Software License

In short, when you submit code changes, your submissions are understood to be under the same [MIT License](http://choosealicense.com/licenses/mit/) that covers the project. Feel free to contact the maintainers if that's a concern.

## Report bugs using GitHub's [issues](../../issues)

GitHub issues are used to track public bugs.
Report a bug by [opening a new issue](../../issues/new/choose); it's that easy!

## Write bug reports with detail, background, and sample code

**Great Bug Reports** tend to have:

- A quick summary and/or background
- Steps to reproduce
  - Be specific!
  - Give sample code if you can.
- What you expected would happen
- What actually happens
- Notes (possibly including why you think this might be happening, or stuff you tried that didn't work)

People _love_ thorough bug reports. I'm not even kidding.

## Use a Consistent Coding Style

This project uses:

- [Ruff](https://github.com/astral-sh/ruff) for linting and formatting
- [Pyright](https://github.com/microsoft/pyright) for type checking

Run `script/check` to lint and type-check your code before submitting, or `script/lint` to auto-format and fix linting issues.

**Local validation:** Run `script/hassfest` to validate your integration against Home Assistant's quality standards using the official validation tools. This checks manifest.json, translations, services.yaml (service action definitions), and integration structure locally before pushing to GitHub.

## GitHub Copilot Support

This project includes [prompt files](./.github/prompts/) to help you work more efficiently with GitHub Copilot. These reusable templates provide context and requirements for common tasks:

- **Add New Sensor** - Create sensors with proper structure
- **Add New Service** - Implement services with validation
- **Add Config Option** - Add configuration options to flows
- **Add Entity to Device** - Expand device capabilities
- **Debug Coordinator Issue** - Diagnose data update problems
- **Update Translations** - Manage multilingual strings

**Example usage in Copilot Chat:**

```text
#file:Add New Sensor.prompt.md Add a temperature sensor
```

See the prompt files in `.github/prompts/` for details on using these templates.

## Code Quality

This blueprint follows Home Assistant's [integration quality standards](https://developers.home-assistant.io/docs/core/integration-quality-scale/) as best practices. The code includes:

- ✅ Comprehensive docstrings with links to official documentation
- ✅ Full type hints for better IDE support
- ✅ Config flow with reauthentication support
- ✅ Proper error handling and entity unavailability
- ✅ Coordinator pattern for efficient data fetching

**Don't worry!** You don't need to maintain all of this. The blueprint gives you a solid, well-documented starting point. Feel free to simplify or adapt anything to your needs - the goal is to help you get started quickly with good patterns, not to overwhelm you with requirements.

## Test your code modification

This project comes with a complete development environment in a container, easy to launch
if you use Visual Studio Code. With this container you will have a standalone
Home Assistant instance running and already configured with the included
[`configuration.yaml`](./config/configuration.yaml) file.

You can also run tests using `script/test` to ensure your changes don't break existing functionality.

### Docker cleanup after development

Follow [Docker cleanup at task closeout](AGENTS.md#docker-cleanup-at-task-closeout) after validation and review. Record generated devcontainer images, including any `vsc-*` tags with `-features` or `-features-uid` suffixes, before removing the devcontainer. Check references again before removing the unused task images.

Home Assistant runtime config and Node dependencies use tmpfs, and the Python environment and caches live in the disposable container layer. The standard setup has no persistent Docker volumes. Preserve unexpected mounts until ownership and use are verified. Keep saved host Home Assistant config and production Home Assistant outside this cleanup.

## License

By contributing, you agree that your contributions will be licensed under its MIT License.
