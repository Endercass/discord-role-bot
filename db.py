"""KV store: {"roles": {role_id: creator_user_id}, "banners": {guild_id: {channel_id, message_id}}}.
Also the offline editor for the roles half.

    python db.py list
    python db.py add <role_id> <user_id>
    python db.py rm <role_id>
"""
import json
import os
import sys

PATH: str = os.getenv("ROLE_DB", "roles.json")


def load(path=PATH):
    try:
        with open(path) as f:
            d = json.load(f)
    except FileNotFoundError:
        return {"roles": {}, "banners": {}}
    if "roles" not in d:  # migrate pre-banner files: they *were* the flat role map
        d = {"roles": d, "banners": {}}
    d.setdefault("banners", {})
    return d


def save(d, path=PATH):
    with open(path, "w") as f:
        json.dump(d, f, indent=2, sort_keys=True)


def _main(argv):
    cmd, args = (argv[0] if argv else "list"), argv[1:]
    d = load(PATH)  # PATH read at call time, not bound as a default
    roles = d["roles"]
    if cmd == "list":
        for rid, uid in sorted(roles.items()):
            print(f"{rid}\t{uid}")
        print(f"-- {len(roles)} role(s) in {PATH}", file=sys.stderr)
    elif cmd == "add" and len(args) == 2:
        roles[str(int(args[0]))] = int(args[1])  # int() validates, str key keeps JSON honest
        save(d, PATH)
    elif cmd == "rm" and len(args) == 1:
        if roles.pop(str(int(args[0])), None) is None:
            sys.exit(f"no such role id: {args[0]}")
        save(d, PATH)
    else:
        sys.exit(__doc__)


def _test():
    import tempfile
    p = tempfile.mktemp(suffix=".json")
    assert load(p) == {"roles": {}, "banners": {}}, "missing file must read as empty"
    save({"roles": {"1": 2}, "banners": {}}, p)
    assert load(p) == {"roles": {"1": 2}, "banners": {}}

    legacy = tempfile.mktemp(suffix=".json")
    with open(legacy, "w") as f:
        json.dump({"1": 2}, f)  # old flat-map shape, pre-banner
    assert load(legacy) == {"roles": {"1": 2}, "banners": {}}, "legacy flat file must migrate"
    os.remove(legacy)

    global PATH
    PATH = p
    _main(["add", "10", "20"])
    assert load(p)["roles"] == {"1": 2, "10": 20}
    _main(["rm", "1"])
    assert load(p)["roles"] == {"10": 20}
    try:
        _main(["rm", "999"])
        raise AssertionError("rm of unknown id must fail")
    except SystemExit:
        pass
    os.remove(p)
    print("db ok")


if __name__ == "__main__":
    (_test if sys.argv[1:2] == ["selftest"] else lambda: _main(sys.argv[1:]))()
