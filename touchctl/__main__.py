"""python3 -m touchctl gui | daemon | tablet on|off"""
import sys

USAGE = "usage: python3 -m touchctl gui | daemon | tablet on|off | doctor [--fix]"


def doctor(fix: bool) -> int:
    """Check dependencies from the terminal; with --fix, offer to install what is missing."""
    from . import deps
    results = deps.check_all()
    for d in results:
        mark = "ok     " if d.ok else ("missing" if not d.optional else "optional")
        print("%-8s %s%s" % (mark, d.label, (": " + d.detail) if d.detail and not d.ok else ""))
    todo = [d for d in results if not d.ok]
    if fix:
        for d in todo:
            plan = deps.install_plan(d.id)
            if not plan:
                print("\n%s: %s" % (d.label, deps.manual_hint(d.id)))
                continue
            print("\n%s\n  will run: %s%s" % (d.label, plan.command_line(), ("\n  " + plan.note) if plan.note else ""))
            try:
                if input("  run it? [y/N] ").strip().lower() != "y":
                    continue
            except EOFError:
                continue
            ok, msg = deps.run_plan(plan, lambda line: print("  " + line, end=""))
            print("  " + ("done" if ok else "failed: " + msg))
    return 1 if any(not d.optional for d in todo) else 0


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else "gui"
    if cmd == "gui":
        from .gui import main as gui_main
        return gui_main()
    if cmd == "daemon":
        from .daemon import main as daemon_main
        return daemon_main()
    if cmd == "tablet" and len(argv) == 3 and argv[2] in ("on", "off"):
        from . import tablet
        for note in (tablet.enable() if argv[2] == "on" else tablet.disable()):
            print(note)
        return 0
    if cmd == "doctor":
        return doctor("--fix" in argv[2:])
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
