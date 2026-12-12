# Investigate Vim result scrolling at end of turn

Filed as: 261212-vim-end-of-turn-scroll
FKA:
AKA: canonicalization viewport jump, output scrolls off screen
Legacy index:
keywords: surface, investigation, inception, usability, vim

The operator reports that end-of-turn canonicalization can scroll completed
output entirely above the viewport when the cursor is on the last line,
leaving that line at the top of the window. Reproduction is pending.
The result should stay visible when following a turn to completion.

Replay a bounded Vim run in a window shorter than its output, with the cursor
at the final line. Capture cursor line, first and last visible lines, and
the run region before and after streaming, final projection, and
canonicalization. Use those observations to locate the jump and specify
viewport behavior for cursor-following and scrolled-back operators.
