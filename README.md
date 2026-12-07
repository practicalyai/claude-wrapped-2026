# Claude Wrapped 2026

Turn the Claude Code history on your computer into a year-in-review you can tap through. Guess how many hours you spent with Claude, see your busiest weeks rise into a landscape, and find out how many actions Claude took after a single prompt.

![Three Claude Wrapped cards rendered from fictional activity](preview.png)

*The preview uses fictional sessions. Your cards are built from the history available on your machine.*

## Install

Use **Claude Code on your computer**, either in the terminal or in the Claude desktop app’s **Code** tab with **This computer** selected. You’ll need Python 3.8 or newer. For PNG cards, you’ll also need a local Chrome, Chromium or Edge installation.

**From a terminal on macOS or Linux**, run this once:

```bash
git clone https://github.com/practicalyai/claude-wrapped-2026.git "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/claude-wrapped"
```

**Prefer a ZIP?** [Download the installable skill](https://github.com/practicalyai/claude-wrapped-2026/raw/refs/heads/main/claude-wrapped.zip), unzip it, and move the enclosed `claude-wrapped` folder into `~/.claude/skills/`. The file Claude looks for is `~/.claude/skills/claude-wrapped/SKILL.md`.

## Make your Wrapped

1. Open a fresh local Claude Code session in a folder where you want to keep the results.
2. Enter `/claude-wrapped`. For a different year, use `/claude-wrapped 2025`.
3. Claude counts your activity, reads a compact overview to interpret it, and renders your story. Open the `index.html` it gives you. Tap the right or left side to move, use the arrows on a keyboard, or press space to pause.
4. Pick individual PNGs from `cards/` to share. They’re sized for Stories at 1080 × 1920.

The full run gives Claude selected excerpts from your local history. If you prefer to skip that reading, enter `/claude-wrapped counts only`.

## Inside the story

| Wrapped | Unwrapped · private |
| --- | --- |
| How much time you spent, your longest streak and the hour you sent the most prompts | Where you had to correct Claude and which feedback kept coming up |
| The kinds of work you returned to, ranked by active hours | Requests you repeated across sessions and skills that might already cover them |
| Your most-used skills, connectors, models and longest solo run | Projects that went quiet and what the available history actually shows |
| Your working style, your year as a book, and a summary card | Up to three changes to try next year, with the evidence behind each one |

Slide selection follows the evidence. A quiet week can make a good Wrapped. A handful of sessions gives Claude less basis for a long-term pattern.

## Where the numbers come from

The [collector](scripts/collect.py) reads retained Claude Code transcripts under `~/.claude/projects/`, or the directory selected by `CLAUDE_CONFIG_DIR`. It filters to the requested calendar year in local time. Your cover shows the first and last dates the collector found. Regular Claude.ai chats, deleted sessions and sessions stored only on another computer are outside that history.

- **Active hours** sum the time between consecutive events in the same session when the gap is five minutes or less. Parallel sessions can contribute overlapping time.
- **Prompts** count human turns after filtering scheduled and system-generated records. Repeated records with the same event ID count once.
- **Longest solo run** counts tool calls between human prompts in a session. This can include subagent activity.
- **Use rankings and working style** combine counted activity with Claude’s reading of the sessions. Correction counts use phrase matching and can miss corrections or catch unrelated wording.

## Files and privacy

| Output | What it contains |
| --- | --- |
| `index.html` | The offline story, both acts, and embedded private data, including prompt text. Keep this file on your device. |
| `stats.json`, `digest.json`, `labels.json`, `insights.json` | The working data for counting and interpretation. These can include prompt excerpts, titles, project names and paths. Keep these files private. |
| `cards/*.png` | Pictures of individual share slides. Review the pictures you choose to post. Private slides have no PNG export. |

The Python scripts run locally. During the full run, excerpts that Claude reads become part of your Claude conversation. The story itself opens offline, with its fonts embedded. There is no newsletter signup step to use the skill.

## Troubleshooting

**The slash command doesn’t appear.** Open a new *local Code* session after installing. Check that the skill folder contains `SKILL.md` directly. A second enclosing folder from an unzip can hide it from discovery. [Claude Code skill locations](https://code.claude.com/docs/en/skills#choose-where-skills-load)

**Claude reports no sessions.** Check the year, the machine, and the local Claude configuration directory. The regular Claude chat website cannot scan files in your home directory.

**The HTML opens but there are no PNGs.** The builder checks standard macOS application locations and browser executables on PATH. Install a supported browser, then ask Claude to render the cards again into a fresh output folder.

## How the skill works

The [skill instructions](SKILL.md) guide Claude through three stages. The [collector](scripts/collect.py) computes the metrics. The [reading tool](scripts/overview.py) gives Claude evidence for the use labels and private reflection. The [renderer](scripts/build.py) fills the bundled [story template](assets/template.html) and exports the shareable slides. The same template and fonts travel with every installation.

## More from PracticalyAI

If you enjoyed making your Wrapped, get a two-minute daily email with AI tools and workflows you can try yourself. [Subscribe to the free PracticalyAI newsletter](https://www.practicaly.ai/subscribe).

Unofficial community project. The skill code and template use the [MIT License](LICENSE). The [bundled fonts](assets/fonts/) include their SIL Open Font Licenses.
