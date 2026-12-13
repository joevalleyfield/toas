Filed as: 261213-fence-shaped-tool-calls
FKA:
AKA: fence-shaped tool calls
Legacy index:

keywords: surface, explore, inception, usability, markdown, transcript

Related: `260803-language-exec-fenced-block-lane`; `261213-unify-fence-verbs-and-prompt`; `261213-code-fence-native-replace-block-lane`

# Fence-shaped tool calls

## Intent

Generalize active Markdown fences so header attributes carry the small arguments and the fenced body carries the "big arg" (the payload where indentation and escaping are fiddly in JSON/YAML), letting the fence-lane prompt stop advertising the YAML fallback.

## Why This Exists (North Star)

`write`, `exec`, and the proposed `replace` lane are specific instances of one pattern: structured small args in the fence info string, raw unescaped content in the body. Keeping this inception note marks the destination without expanding the scope of `261213-unify-fence-verbs-and-prompt` or `261213-code-fence-native-replace-block-lane`.

## Exit From Inception

Revisit once `261213-unify-fence-verbs-and-prompt` and `261213-code-fence-native-replace-block-lane` settle the concrete verb/staging/prompt model, then define the general tool-to-fence mapping and which YAML fallbacks remain (if any).
