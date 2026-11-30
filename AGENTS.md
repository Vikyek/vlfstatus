# Agent & Developer Rules for vlfstatus

- **Verification**: Run `python3 -m unittest discover -s tests` before committing changes to `vlfstatus` or `fetch_quota.py`.
- **Docs & Packaging Sync**: Keep `README.md`, `man1/vlfstatus.1`, `install.sh`, `PKGBUILD`, and `.SRCINFO` (`makepkg --printsrcinfo > .SRCINFO`) aligned with CLI flags and behavior.
- **Backwards Compatibility**: Preserve `wlfstatus -> vlfstatus` symlink compatibility in `install.sh`.
