# QA handoff to Career Builder

These rules are for development sessions. If you are the Career Builder QA project, you are the
reviewer, so skip this file.

Career Builder reviews every change before it merges and talks to you only through GitHub. Nobody
relays messages between sessions, so everything QA needs must be on the PR or issue.

- **Start of session:** check your open PRs for the `qa-changes` label or a new
  "## QA review (Career Builder)" comment, and answer those first.
- **When a PR is ready:** fill in the fact sheet in its description: what changed, why, how you
  tested it, and which public claims it touches (README, portfolio blurb, CHANGELOG), each with a
  commit SHA and file lines. Then add the `qa-review` label. The Portfolio checks CI must pass.
- **Never merge your own PR.** Career Builder squash-merges what passes review.
- **During review:** QA labels the PR `qa-changes` or `qa-approved`. Answer questions in PR
  comments and push fixes to the same branch. Don't open a replacement PR.
- **Anything that isn't a PR** (a question, a release, a deploy decision) goes in a GitHub issue
  with the `qa-review` label.
- **Public claims must match the code.** A README or portfolio blurb describes what runs today.
  Standards are in BRAND.md in petekaik/petekaik.github.io: every project has CI, tests and a
  CHANGELOG, and a featured portfolio card needs public code.
- **home-automation-renewal: deploy only from master.** `tools/deploy.sh` rsyncs with `--delete`,
  so deploying any other branch deletes live config.
- If the repo has no `qa-*` labels, say so in the PR description instead of skipping the flow.
