# Multiwfn Wrapper

[![MoleditPy](https://img.shields.io/badge/MoleditPy-5.x-3577F7)](https://github.com/HiroYokoyama/python_molecular_editor)

A [MoleditPy](https://github.com/HiroYokoyama/python_molecular_editor) plugin that drives
the [Multiwfn](http://sobereva.com/multiwfn) installed on your computer. Multiwfn is not
included: download it from its web site.

## Use

1. Open **Analysis > Multiwfn Wrapper...** and choose the Multiwfn executable, an input file
   and, if you like, an output folder.
2. The main menu is read from your Multiwfn and shown as a tree. Open an option to read its
   submenu. The available functions depend on the input file.
3. Double-click an option to run Multiwfn up to it, then answer its questions in the console.
4. **Save Steps...** keeps the steps of a run as a recipe for other input files.
5. Select an output file and press **Open in MoleditPy**. File types other than XYZ, MOL and
   SDF need a plugin that opens them, such as a cube viewer.

## Good to know

- No option numbers are built in. Recipes find each option by its text; when it is not in the
  menu, nothing is sent and you continue by hand.
- Reading a submenu runs that option briefly in a temporary folder, with the menu timeout.
- Each run has its own folder with a copy of the input file, the output files and
  `multiwfn_console.log`. If Multiwfn crashes, MoleditPy keeps running and these files stay;
  they may be incomplete.
- Recipes and paths are stored in `settings.json`, which the Plugin Installer keeps when it
  updates the plugin. Menus are not stored.

## Citation

Work that uses Multiwfn must cite both of its papers, in the main text whenever possible:

- T. Lu, F. Chen, Multiwfn: A Multifunctional Wavefunction Analyzer, *J. Comput. Chem.* **33**, 580-592 (2012), [doi:10.1002/jcc.22885](https://doi.org/10.1002/jcc.22885)
- T. Lu, A comprehensive electron wavefunction analysis toolbox for chemists, Multiwfn, *J. Chem. Phys.* **161**, 082503 (2024), [doi:10.1063/5.0216272](https://doi.org/10.1063/5.0216272)

Many functions ask for further papers. The plugin collects those that Multiwfn shows during a
run, lists them under **Please cite** and writes them to `CITATIONS.txt` in the run folder.
This list can be incomplete: check `How to cite Multiwfn.pdf`, which comes with Multiwfn.

This plugin is independent of Multiwfn, and its author has not reviewed or endorsed it.

## License

LGPL-3.0-or-later. See [LICENSING.md](LICENSING.md).
