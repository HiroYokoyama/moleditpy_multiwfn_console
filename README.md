# Multiwfn Console

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25656929.svg)](https://doi.org/10.5281/zenodo.25656929)
[![MoleditPy](https://img.shields.io/badge/MoleditPy->=5.0.0-3577F7)](https://github.com/HiroYokoyama/python_molecular_editor)
[![CI](https://github.com/HiroYokoyama/moleditpy_multiwfn_console/actions/workflows/test.yml/badge.svg)](https://github.com/HiroYokoyama/moleditpy_multiwfn_console/actions/workflows/test.yml)
[![GitHub Downloads](https://img.shields.io/github/downloads/HiroYokoyama/moleditpy_multiwfn_console/total)](https://github.com/HiroYokoyama/moleditpy_multiwfn_console/releases)
![License](https://img.shields.io/badge/license-LGPL--3.0--or--later-blue)

A [MoleditPy](https://github.com/HiroYokoyama/python_molecular_editor) plugin that drives
the [Multiwfn](http://sobereva.com/multiwfn) installed on your computer. Multiwfn is not
included: download it from its web site.

![MoleditPy with the Multiwfn Console: the menu tree, the console and the ELF of benzene](https://raw.githubusercontent.com/HiroYokoyama/moleditpy_multiwfn_console/main/img/multiwfn_console.png)

*Benzene: the electron localization function (ELF) written by Multiwfn and opened in the Cube
File Viewer plugin, isovalue 0.8.*

## Install

Get it from **Plugin > Plugin Installer** in MoleditPy, or unpack the ZIP of the
[latest release](https://github.com/HiroYokoyama/moleditpy_multiwfn_console/releases/latest) into `~/.moleditpy/plugins`.

## Use

1. Open **Analysis > Multiwfn Console...** and choose the Multiwfn executable, an input file
   and, if you like, an output folder.
2. The main menu and its submenus are read from your Multiwfn and shown as a tree, which you can
   search. Deeper menus are read, and can be found, once you open their option. The available functions depend on the input file.
3. Double-click an option to run Multiwfn up to it, then answer its questions in the console.
4. **Save Steps...** keeps the steps of a run as a recipe for other input files.
5. Select an output file and press **Open in MoleditPy**. File types other than XYZ, MOL and
   SDF need a plugin that opens them, such as a cube viewer.

## Good to know

- No option numbers are built in. Recipes find each option by its text; when it is not in the
  menu, nothing is sent and you continue by hand.
- Reading a submenu runs that option briefly in a temporary folder, with the menu timeout.
- Each run has its own folder with a copy of the input file, the output files and
  `multiwfn_console.log`. The log records the versions, the command and everything typed and
  printed. If Multiwfn crashes, MoleditPy keeps running and these files stay; they may be
  incomplete.
- Multiwfn's own windows are shown. **Suppress most Multiwfn windows** holds back most of them.
  MoleditPy stays usable while one is open. Leave it with its RETURN button: closing it with X
  ends Multiwfn.
- Recipes and paths are stored in `settings.json`, which the Plugin Installer keeps when it
  updates the plugin. Menus are not stored.

## License

LGPL-3.0-or-later. See [LICENSING.md](LICENSING.md).

## Citation

**Please cite both** Multiwfn and this plugin.

**Multiwfn**, with both of its papers, in the main text whenever possible:

- T. Lu, F. Chen, Multiwfn: A Multifunctional Wavefunction Analyzer, *J. Comput. Chem.* **33**, 580-592 (2012), [doi:10.1002/jcc.22885](https://doi.org/10.1002/jcc.22885)
- T. Lu, A comprehensive electron wavefunction analysis toolbox for chemists, Multiwfn, *J. Chem. Phys.* **161**, 082503 (2024), [doi:10.1063/5.0216272](https://doi.org/10.1063/5.0216272)

Many Multiwfn functions ask for further papers. The plugin collects those that Multiwfn shows
during a run, lists them under **Please cite** and writes them to `CITATIONS.txt` in the run
folder. This list can be incomplete: check `How to cite Multiwfn.pdf`, which comes with Multiwfn.

**This plugin**:

- H. Yokoyama, Multiwfn Console for MoleditPy, Zenodo (2026), [doi:10.5281/zenodo.25656929](https://doi.org/10.5281/zenodo.25656929)

This plugin is independent of Multiwfn, and its author has not reviewed or endorsed it.
