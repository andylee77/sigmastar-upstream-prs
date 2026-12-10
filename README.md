# SigmaStar Infinity6C: the upstream PRs

The page: https://andylee77.github.io/sigmastar-upstream-prs/

The pull requests that bring the SigmaStar Infinity6C port (SSC377, SSC378) to
[raptor-hal](https://github.com/gtxaspec/raptor-hal), [raptor](https://github.com/gtxaspec/raptor),
[thingino-firmware](https://github.com/themactep/thingino-firmware) and
[thingino-onvif](https://github.com/themactep/thingino-onvif), by repo and group, with each PR's
state, CI, reviews, what it waits on, and what comes next.

## How it updates

- `data/prs.json` lists the PRs: each one's URL, group, the PRs it depends on, what else it waits
  on, and any camera result still to follow as a comment. It changes when a PR is added or a
  result comes in.
- `.github/workflows/pages.yml` runs `pr-view.py` every 30 minutes, on every push and on demand.
  It reads each PR's public data from GitHub with the workflow's own token and deploys the page.
- The same PRs are on the [project board](https://github.com/users/andylee77/projects/2).

## Run it yourself

```sh
python3 pr-view.py --data data/prs.json --public --out _site
```

Needs Python 3 and the GitHub CLI (`gh`), logged in or with `GH_TOKEN` set.

## License

MIT, see [LICENSE](LICENSE).
