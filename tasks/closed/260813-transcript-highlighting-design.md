Filed as: 260813-transcript-highlighting-design
FKA:
AKA: Vim transcript highlighting; Markdown transcript syntax; role-aware transcript rendering; transcript semantic highlighting
Legacy index:

keywords: surface, explore, historical, usability, markdown, vim, transcript, syntax

Related: `260803-language-exec-fenced-block-lane`; `260614-architecture-follow-through-coordination`; `261228-vim-syntax-results-and-exec-fences`

# Transcript Highlighting Design Exploration

## Resolution (2026-12-28)

Vim uses transparent turn regions and distinct semantic syntax groups over
Markdown. All visible turns retain their role identity. USER and CONTROL
contain flat RESULT and nested ASSISTANT regions. A new heading replaces
the preceding region. A channel interrupts the subregion and owns its inner
turns. Theme links style headings and delimiters while delegated Vim syntax
styles supported code and output. The [language and result follow-on](261228-vim-syntax-results-and-exec-fences.md)
records the supported forms. Markdown auto-activation is content-gated and
honors `g:toas_auto_syntax = 0`.

The earlier unconditional role reset contradicted [transcript parsing](../../src/toas/transcript.py).
In a Bash heredoc it invented an assistant turn and a channel fold, then
treated the closing backticks as an opener and hid the real result. In
[Vim syntax](../../vim/syntax/toas_transcript.vim), a matching delimiter at
the opening indentation with at least the opening length now protects the
whole body. Only roles outside fences reset turns. Channel folds consume
the resulting syntax identities.

For unfinished drafts, a delegated main fence can recover at the first
role if the closer is missing. A subsequent channel with its own fence and
an orphan channel end also signals a missing closer. This is an editor
heuristic. Fences inside channels require their delimiter. Vim scans
candidate lines once per changed buffer tick and rebuilds fence rules only
when recovery positions change.

## Evidence

- [Vader syntax probes](../../tests/vim/transcript_syntax_probe.vader) cover
  multi-turn identity, theme links, activation, subregions, adaptive fenced
  content, nested output and draft recovery. The [fold driver](../../tests/vim/channel_folds.vim)
  changes a distant closer in place and checks the resulting role, result and
  channel fold boundaries without reloading.
- Offline Bash execution preserved the literal role and channel lines in
  one authored turn. After a Vim edit, a second step returned revised stdout
  and two history heads. A four-backtick Python script with an embedded
  shorter delimiter generated a four-backtick stdout block. Headless Vim
  kept both bodies in their fences and folded only the real channel.

## Release Note

Vim keeps literal role, result and channel headings inside closed code and
output fences. The next real turn and result stay visible, and channel folds
track closing-delimiter edits.
