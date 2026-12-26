from multiwfn_console.menu_parser import (
    Menu,
    MenuItem,
    classify,
    ended_by_eof,
    last_menu,
    parse_item_line,
    strip_eof_error,
)


def pairs(line):
    return [(i.key, i.label) for i in parse_item_line(line)]


def test_columns():
    assert pairs(" 8 Orbital tools           9 Bond tools") == [
        ("8", "Orbital tools"),
        ("9", "Bond tools"),
    ]
    assert pairs(" 16 CM5 charge    -16 Scaled charge") == [
        ("16", "CM5 charge"),
        ("-16", "Scaled charge"),
    ]
    assert len(pairs(" 12 AAA         13 BBB       14 CCC")) == 3


def test_values_are_not_columns():
    assert len(pairs(" 3 Iterations, current:  3 cycles")) == 1
    assert len(pairs(" 4 Range, current:  6.000 Bohr")) == 1
    assert len(pairs(" 17 Hole, ref. point:   0.00000   0.00000")) == 1


def test_results_are_not_items():
    assert pairs(" 1 C   0.1234") == []
    assert pairs("    1(C ) --> Charge:  6.0") == []
    assert last_menu(" 1 C   0.12\n 2 H   0.34\n") is None


def test_last_of_two_menus_without_a_blank_line():
    menu = last_menu(
        " 0 Return\n 1 First\n 2 Second\n Choose a grid\n 1 Low\n 2 High\n"
    )
    assert menu.title == "Choose a grid"
    assert menu.keys == ("1", "2")


def test_section_heading_inside_a_menu():
    menu = last_menu(
        " -1 Return\n 0 Custom\n    ----- Functions -----\n 1 Density\n 2 Spin\n"
    )
    assert menu.keys == ("-1", "0", "1", "2")
    assert menu.title == "Functions"


def test_prompt_after_a_menu_is_not_a_menu():
    text = " 0 Return\n 1 First\n Note one\n Note two\n Please input i,x,k\n"
    assert last_menu(text) is None


def test_find_uses_the_label_and_never_the_number():
    menu = Menu(
        "", [MenuItem("1", "Mayer analysis"), MenuItem("3", "Set grid, current: fine")]
    )
    assert menu.find("Mayer analysis", "9").key == "1"
    assert menu.find("Set grid, current: coarse").key == "3"
    assert menu.find("Something else", "1") is None


def test_find_ambiguous_label():
    menu = Menu("", [MenuItem("1", "Same"), MenuItem("2", "Same")])
    assert menu.find("Same") is None
    assert menu.find("Same", "2").key == "2"


def test_a_label_is_never_guessed():
    menu = Menu(
        "",
        [
            MenuItem("4", "Output current wavefunction as .wfx file"),
            MenuItem("5", "Output current wavefunction as .wfn file"),
            MenuItem("6", "Delta-g (promolecular approximation)"),
        ],
    )
    assert menu.find("Output current wavefunction as .cub file", "5") is None
    assert menu.find("Delta-g (Hirshfeld partition)", "6") is None
    assert menu.find("Output current wavefunction as .wfn file", "4").key == "5"


def test_find_ignores_shown_values():
    for old, new in (
        (
            "Process grid data (No grid data is presented currently)",
            "Process grid data",
        ),
        ("Spacing of grid points:  0.250000", "Spacing of grid points:  0.100000"),
        ("Define fragment 1 (to be defined)", "Define fragment 1"),
        (
            "User function (iuserfunc=   -3), see manual",
            "User function (iuserfunc=  1), see manual",
        ),
    ):
        assert (
            Menu("", [MenuItem("1", new), MenuItem("2", "Other")]).find(old).key == "1"
        )


def test_quoted_labels():
    assert last_menu(' 0 Return\n 1 "Polar" + analytic\n 2 "Polar" only\n').keys == (
        "0",
        "1",
        "2",
    )


def test_windows():
    assert MenuItem("0", "View molecular structure").may_open_window
    assert not MenuItem("1", "Export surface extrema").may_open_window


def test_eof_is_told_from_a_crash():
    eof = " prompt\nforrtl: localised\nforrtl: severe (24): end-of-file during read\n"
    assert ended_by_eof(eof)
    assert strip_eof_error(eof) == " prompt\n"
    assert classify(eof, "", [], False, False).status == "input"
    fortran = "At line 5 of file a.f90\nFortran runtime error: "
    assert ended_by_eof(fortran + "End of file\n")
    assert not ended_by_eof(fortran + "No such file or directory\n")
    crash = " prompt\nforrtl: severe (174): SIGSEGV\n"
    assert not ended_by_eof(crash)
    assert classify(crash, "", [], False, False).status == "crash"
