# AI Log — AgentMesh

A running log of how AI assistance was used during design and implementation, what it got wrong or what was rejected, and how it was corrected or verified.

| Phase / Used AI for | What it got wrong or I rejected | How I fixed it |
|---|---|---|
| Architecture draft | Gave `83.3` for 8 successes and 2 failures; its formula gives `71.4` | Corrected the example (`100 × (8 + 2) / (8 + 2 + 4) = 71.4`) |
| Architecture draft | Limited fake accounts with no concrete rule | Added requester weighting (`max(0, (requester R - 50) / 50)`) and owner-pair decay caps (`1, 0.5, 0.25, 0`) |
