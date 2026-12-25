#!/usr/bin/env python3
"""Build provision_operator.py's binding file. Offline; no provider calls; no values.

Inputs (all private, names/IDs only):
  original   the step-1 baseline (existing service IDs are pinned to it)
  new_ids    the new-resources evidence: {"services": {role: id}, "volumes": {...}}
  inventory  a FRESH names-only inventory in the same schema as the baseline,
             captured right before the writer and covering all 12 services.
             It must come from a source that lists sealed names (the Railway
             connector's describe output); CLI variable lists omit them.

Writes a new 0600 file under ~/.codex/private/ and prints names and status only.
"""
import sys
# Round 8 (rt-gremlin out-of-class note): never write bytecode next to the gate5 files (a deploy/gate5/__pycache__
# would make the sitting runner refuse CODE_UNLISTED mid-sitting), however this script is launched. Set before any
# gate5 module is imported.
sys.dont_write_bytecode = True
import errno, json, os  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import provision_operator as op  # noqa: E402
import freeze_plan as fp  # noqa: E402

class Refused(ValueError):
    pass

safe_text = fp.safe_text  # round 15: the one terminal-safe rule (printable ASCII kept, everything else escaped)

def need(ok, code):
    if not ok:
        raise Refused(code)

def build(original, new_ids, inventory):
    try:
        return _build(original, new_ids, inventory)
    except (KeyError, TypeError, AttributeError, IndexError):
        # Round 25 (rt-gremlin next_step): the baseline and an export as the second file went through check_baseline, which names what is wrong; what is left is the shape of the inventory.
        raise Refused('INPUT_IS_NO_EXPORT:inventory') from None

def _build(original, new_ids, inventory):
    # Round 8 (rt-gremlin crash-on-input:39): a wrong file (a JSON array, a string...) refuses by name.
    need(type(original) is dict and type(new_ids) is dict and type(inventory) is dict, 'INPUT_NOT_AN_OBJECT')
    base = fp.check_baseline(original)
    if 'environment' in new_ids:
        # Round 13 (rt-nemesis out-of-class:249): the new-resources (ADOPT) evidence itself, a production export, is
        # accepted: the adopted ids are read from it through the one export model.
        try:
            adopted = fp.check_baseline(new_ids)
        except fp.Refused as e:
            raise Refused('NEW_IDS_' + str(e)) from None
        new_ids = {'services': {n: adopted['services'][n]['id'] for n in fp.NEW},
                   'volumes': {n: adopted['volumes'][n]['id'] for n in fp.NEW_VOLUMES}}
    env = inventory['environment']
    need(env['project']['id'] == op.AUTHORIZED_TARGET['project_id'] and env['environment']['id'] == op.AUTHORIZED_TARGET['environment_id']
         and env['project']['name'] == 'zbm-zbc' and env['environment']['name'] == 'production', 'TARGET')
    need(env['project']['id'] == original['environment']['project']['id']
         and env['environment']['id'] == original['environment']['environment']['id'], 'TARGET_CHANGED')
    pinned = {s['service']['name']: s['service']['id'] for s in original['services']}
    # Round 12 (path A): the baseline already holds all 12 roles; new-resources ADOPTED the 5 new ones, so new_ids
    # (its evidence facts) must be exactly the baseline's ids for those roles: nothing can be repointed through them
    # (round 7's rt-usurper mass-assignment:37 rule, now an equality).
    need(type(new_ids.get('services')) is dict
         and new_ids['services'] == {n: pinned.get(n) for n in fp.NEW}, 'NEW_IDS_NOT_ADOPTED')
    # Round 13 (rt-labyrinth substitution-accepted:48): the adopted volume ids are the baseline's too.
    need(new_ids.get('volumes') == {n: base['volumes'][n]['id'] for n in fp.NEW_VOLUMES}, 'NEW_IDS_NOT_ADOPTED')
    roles = {s for s, n in op.c.REQUIRED | set(op.c.URLS)}
    need(set(pinned) == roles, 'ROLE_SET')
    rows = {}
    for s in inventory['services']:
        name = s['service']['name']
        need(name in roles, 'INVENTORY_SERVICE:' + op.c.outside(name, 'NOT_ONE_OF_THE_TWELVE'))
        need(name not in rows, 'INVENTORY_SERVICE:' + name + ':TWICE')
        need(s['service']['id'] == pinned[name], 'ID_MISMATCH:' + name)
        need(s.get('stagedChanges') == [], 'STAGED_CHANGES_PRESENT:' + name)  # D04: writer needs zero staged
        names = s['variableNames']
        need(type(names) is list and all(type(n) is str for n in names), 'NAMES:' + name)
        rows[name] = {'id': pinned[name], 'complete_names': True, 'names': sorted(names)}
    need(set(rows) == roles, 'INVENTORY_INCOMPLETE')
    binding = {**op.AUTHORIZED_TARGET, 'services': rows}
    try:
        op.validate(binding)
    except op.Refused:
        raise Refused('BINDING_INVALID') from None
    # Round 13 (rt-inquisitor claim-falsified:writer_binding.py:7): the inventory is read through the ONE export model
    # too (after the named checks above): its repeated views must agree and its ids must be the baseline's.
    try:
        model = fp.check_baseline(inventory)
    except fp.Refused as e:
        raise Refused('INVENTORY_' + str(e)) from None
    need({n: x['id'] for n, x in model['services'].items()} == pinned
         and {n: v['id'] for n, v in model['volumes'].items()} == {n: v['id'] for n, v in base['volumes'].items()},
         'ID_MISMATCH')
    return binding

def load(what, path):
    """One input file; a refusal names which of the three it is, and whether it could not be read or is no JSON."""
    try:
        text = fp.read_ordinary(path, fp.BASELINE_LIMIT, 'INPUT').decode('utf-8')  # round 25 (rt-siphon R24-SI1): kind and size before the first byte
    except UnicodeDecodeError:
        raise Refused('INPUT_NOT_UTF8:' + what + ':SAVE_IT_AS_UTF8') from None
    except (OSError, fp.Refused) as e:
        raise Refused('INPUT_NOT_READ:' + what + ':' + (str(e).removeprefix('INPUT_') if isinstance(e, fp.Refused) else type(e).__name__) + ':LOOK_AT_THAT_FILE') from None
    need(not text.startswith('\ufeff'), 'INPUT_HAS_A_BYTE_ORDER_MARK:' + what + ':SAVE_IT_WITHOUT_ONE')  # round 26 (rt-gremlin GREMLIN-4)
    try:
        return json.loads(text, object_pairs_hook=fp._no_dupes, parse_constant=fp._no_constants)  # round 27 (rt-gremlin GREMLIN-5): as strict as the freeze
    except fp.Refused as e:
        need(str(e) != 'BASELINE_DUPLICATE_KEY', 'INPUT_DUPLICATE_KEY:' + what + ':CORRECT_THAT_FILE')
        raise Refused('INPUT_NON_FINITE_NUMBER:' + what + ':CORRECT_THAT_FILE') from None
    except (ValueError, RecursionError):
        raise Refused('INPUT_IS_NO_JSON:' + what + ':IT_MAY_BE_CUT_OR_ANOTHER_FILE') from None

def main(argv=None):
    ap = op.c.Arguments(description=__doc__)
    ap.add_argument('original'); ap.add_argument('new_ids'); ap.add_argument('inventory'); ap.add_argument('out')
    a = ap.parse_args(argv)
    out = Path(a.out)
    need(out.is_absolute() and str(out.resolve()).startswith(str(Path.home() / '.codex' / 'private') + '/'), 'OUT_MUST_BE_PRIVATE')
    fp.out_place(out)
    need(not os.path.lexists(out), 'OUT_EXISTS:GIVE_ANOTHER_NAME_OR_MOVE_THAT_FILE_AWAY')
    binding = build(*[load(what, getattr(a, what)) for what in ('original', 'new_ids', 'inventory')])
    data = (json.dumps(binding, indent=1, sort_keys=True) + '\n').encode()
    # Round 23 (N19, rt-blackout q2_binding_torn): complete or not at all, and a refusal that says that it was the disk.
    try:
        fp.write_once(out, data, '.tmp-binding-')
    except OSError as e:
        there = os.path.lexists(out)
        raise Refused('THIS_DISK_DID_NOT_TAKE_THE_BINDING:' + errno.errorcode.get(e.errno, 'NO_NUMBER') + (
            ':THE_FILE_IS_COMPLETE_BUT_ITS_NAME_MAY_NOT_BE_ON_THE_DISK:REMOVE_IT_AND_GIVE_THE_SAME_COMMAND_AGAIN' if there else
            ':NOTHING_IS_AT_THE_FINAL_NAME:' + ('MAKE_ROOM' if e.errno in (errno.ENOSPC, errno.EDQUOT) else 'LOOK_AT_THE_DISK') + '_AND_GIVE_THE_SAME_COMMAND_AGAIN')) from None
    # Round 15 (rt-puppeteer untrusted-content-unseparated:65, brief item 4): every provider-derived string is printed
    # through safe_text (json.dumps escapes control characters too; both, so no print path depends on one rule).
    print(safe_text(json.dumps({'status': 'BINDING_WRITTEN', 'services': sorted(binding['services']),
                                'names_per_service': {k: len(v['names'])
                                                      for k, v in sorted(binding['services'].items())}})))
    return 0

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (Refused, fp.Refused) as e:
        # Round 22: nothing a file says is the last word here, also not through a refusal of freeze_plan's model.
        for line in op.c.screen(str(e), getattr(e, 'more', ())):
            print(json.dumps(line), file=sys.stderr)
        print('BINDING_REFUSED: ' + safe_text(e) + '; rollout HOLD.', file=sys.stderr); raise SystemExit(2)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, MemoryError):
        # Round 8: any malformed or deeply nested input is a refusal with exit 2, never a traceback.
        for line in op.c.screen('INPUT_IS_NO_EXPORT', ()):
            print(json.dumps(line), file=sys.stderr)
        print('BINDING_REFUSED: an input file has not the shape of an export; rollout HOLD.', file=sys.stderr); raise SystemExit(2)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - round 15 (brief item 10): never a traceback; the type name only
        for line in op.c.screen('BINDING_NOT_MADE', ()):
            print(json.dumps(line), file=sys.stderr)
        print('BINDING_REFUSED: unexpected ' + safe_text(type(e).__name__) + '; rollout HOLD.', file=sys.stderr); raise SystemExit(2)
