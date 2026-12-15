# Chapter 9 demos

| Demo | Topic | Needs | Shows |
|------|-------|-------|-------|
| `python -m demos.ch9.d01_gate_matrix` | 84 | nothing | Every combination of status, max severity, needs_human and override, with the gate's decision and exit code. |

The rest of Chapter 9 runs on real platforms:

```bash
python scripts/make_target_repo.py
python -m scripts.publish_target --dry-run                       # build work/publish, push nothing
python -m scripts.publish_target --github OWNER/REPO --bitbucket WORKSPACE/REPO
```

Then follow the printed steps and open pull requests from `seed/pickle`
(the gate fails: a confirmed critical) and `seed/safe_refactor` (it passes).
To accept one risk on GitHub, add the label `accept-risk:<id>` (the id is in
the PR comment) as a user listed in `config/gate.yaml`, and re-run the job.

Locally, against any two commits of the target repo:

```bash
python -m reviewer.ci.run --repo work/target --base $(python scripts/sha.py safe_refactor) --head $(python scripts/sha.py dep_bump)
```
