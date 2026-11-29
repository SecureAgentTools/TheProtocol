# The operator switch list

`operator_switches.json` is the one list of the switches an operator carries: key, value, the release that added it, and a note,
per profile (`production`, `sandbox-parity`, `sandbox-membership`). It has two readers, and both go through
`src/agentvault_registry/services/operator_switches.py`, so they cannot differ:

- **The operator provisioner** writes the profile named in `OPERATOR_SWITCH_PROFILE` (on the registry that provisions) into a new
  operator's `.env.operator`. Unset writes nothing: a registry that has not been told a profile provisions as it always did. A name
  the list does not carry refuses before anything is written. Where the list and the parent frame's posture both name a key, the
  list's value is written, once.
- **The roll scripts** (`scratchpad/deps/operator_switches_lib.sh` in the stack) read the list and the module out of the image being
  rolled and apply it with `operator_switches.py apply`: append what is missing, replace a value the list says it supersedes, refuse
  a switch with another value or set twice. `check <script>` fails a roll script whose `*_env` helper sets a switch the list does not
  carry; `compare <profile> <env file>` reads an env against the list, names only.

To add a switch to the next release: add an entry (key, value, profiles, `added`, a note). To retire one: move it to `retired`
(a live operator's line stays inert until a roll drops it). `python3 -I operator_switches.py --file operator_switches.json validate`
checks the file; the registry suite checks it too. The list never holds a secret: a secret-shaped name or a value that is not a
plain word is refused.
