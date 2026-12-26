"""A small stand-in for Multiwfn: same style of menus, none of its text."""

import os
import sys
import time

MAIN = """ "q": Exit program gracefully
                    ************ Main menu ************
 0 Show structure
 1 Values at a point       2 Surface tools
 5 Crash now               6 Hang
 7 Needs orbitals         8 Long print
"""
SURFACE = """
      ============= Surface tools =============
 -1 Return to main menu
 0 Start now
 1 Select function, current: {}
 {} Write surface
"""


def ask():
    line = sys.stdin.readline()
    if not line:
        sys.stdout.write(
            "forrtl: localised text\nforrtl: severe (24): end-of-file during read\n"
        )
        sys.stdout.flush()
        os._exit(24)
    return line.strip()


def out(text):
    sys.stdout.write(text)
    sys.stdout.flush()


def main():
    write_key = os.environ.get("FAKE_WRITE_KEY", "2")
    out(" Fake\n Version 0.1(dev), date: today\n")
    if not os.path.isfile(sys.argv[1]):
        out(" Error: no input\n")
        sys.exit(3)
    function = "density"
    while True:
        out(MAIN)
        choice = ask()
        if choice == "q":
            return
        if choice == "0":
            out(" Atom list:\n    1(O ) --> 8.0\n")
        elif choice == "1":
            out(" Input X,Y,Z of the point, e.g. 1,2,3\n")
            out(f" Value: {ask()}\n")
        elif choice == "5":
            with open("partial.cub", "w") as handle:
                handle.write("half")
            out(" working\n")
            os._exit(139)
        elif choice == "6":
            time.sleep(60)
        elif choice == "8":
            line = " 123    0.12345678    0.12345678    0.12345678    0.12345678\n"
            for _ in range(int(os.environ.get("FAKE_MB", "1"))):
                out(line * (1_000_000 // len(line)))
        elif choice == "7":
            out(" Error: this file has no orbitals!\n Press ENTER button to return\n")
            ask()
        elif choice == "2":
            while True:
                out(SURFACE.format(function, write_key))
                choice = ask()
                if choice == "-1":
                    break
                if choice == "1":
                    out(" Input the function name\n")
                    function = ask()
                elif choice == write_key:
                    with open("surf.cub", "w") as handle:
                        handle.write(function)
                    out(" Written\n")


main()
