# LtMAO-nxt
League modding tools. LtMAO-hai but faster and more up-to-date.

# Installation
1. Download: [LtMAO-nxt.zip](https://github.com/BACKSTAB44/LtMAO/archive/refs/heads/nxt.zip)
2. Extract: `LtMAO-nxt.zip`
3. Run `start.bat`

# Updates

LtMAO-nxt checks for updates when it starts. If a newer release is available, the title bar shows the available version and an update prompt appears.

### Update options

- **Update now:** Downloads and verifies the files that have changed, then restarts LtMAO to install the update.
- **Later:** Dismisses the prompt. You can update later from Settings.
- **Don't ask me again:** Disables update prompts. You can turn them back on with **Check for updates** in Settings.

### Settings

- **Check for updates:** Checks for new releases automatically at startup. Enabled by default. Turning this off disables automatic checks; you can still use the manual check button.
- **Update automatically:** Downloads available updates in the background without asking. The update is installed when you close LtMAO, and the updater then restarts it. Disabled by default.
- **Check for updates:** Manually checks for a release even if automatic checks are disabled. If you are already up to date, you can choose to verify the installation and re-download missing or damaged files.

### What the updater does

- Downloads only files that are missing or different from the latest release, rather than downloading the entire application again.
- Verifies downloaded files before installing them.
- Stages the update first and applies it after LtMAO has closed, avoiding problems with files that are still in use.
- Preserves your `pref/` data, including settings and extracted hashes.
- Removes files that the updater previously installed when a later release drops them. Files that were never part of an installed release are left alone; edits to release-managed application files may be overwritten or removed by an update.

The updater installs the latest **release**, identified by the commit that changes the `version` file. Commits made after that release commit are not included until a new version is released.

**If you are using a Git checkout**, automatic updates are skipped. Update that copy with `git pull` instead.

# Documentation
## Shortcut
1. Launch shortcut: When running the app for first time, a `LtMAO-nxt.lnk` (shortcut file) will be created in same folder as `start.bat`.

![](https://i.imgur.com/5eIWMKJ.png)

2. Desktop shortcut: Can be created in setting tab.

## hash_helper

![](https://i.postimg.cc/7Y0W2XX0/screenshot-1.png)

**Important:** Please wait for all syncing/updating/loading hashes finished before process with any `LtMAO` functions.

1. CDTB Hashes: Auto sync [CommunityDragon](https://github.com/CommunityDragon/CDTB/tree/master/cdragontoolbox) hashes. Can also be manually downloaded at mentioned link. 
2. Extracted Hashes: Extract personally by user. Hashes that can be extracted:
    - binentries:
        - VfxSystemDefinitionData -> particlePath in BIN.
        - StaticMaterialDef -> name in BIN.
    - binhashes: 
        - Joint hashes -> joint names in SKL.
        - Submesh hashes -> submesh names in SKN.
    - game:
        - File path that starts with `assets/` or `data/` in BIN. If file type is `.dds`, extract 2x, 4x dds too.
3. Custom Hashes:
    - Custom Hashes are used by LtMAO-nxt functions such as ritobin and wad_tool.
    - Custom Hashes = User Manually Added Hashes.

`hash_helper` also has generate wad & bin hash tool. Those generated hashes can be added to Custom Hashes with buttons.

## mask_viewer
Edit MaskData's weights inside animation BINs.

![](https://i.postimg.cc/TPY7BxxJ/screenshot-2.png)

## hapiBin
Copy or repair selected BIN data between individual BINs or matching files in folders.

Available operations:
- Copy linked lists.
- Copy VFX emitter and material colors.
- Copy loadscreen and HUD icon paths.
- Add VFX emitters from the source BIN.
- Repair VFX shape properties and BirthTranslation in the source BIN.

Folder mode also processes BIN chunks inside matching WAD files. Backups are enabled by default.

![](https://i.postimg.cc/kgChF8hZ/screenshot-3.png)

## wad_tool
Simple tool to unpack, pack WAD files.

Can bulk unpack multiple WADs into same output with filter. 

![](https://i.postimg.cc/qRNmMGzt/screenshot-5.png)

## sborf
Repair custom League skins using Riot reference files.

- Sort SKL joints to match the Riot skeleton, restore removed Riot joints when requested, and move custom joints to the end.
- Remap the SKL influence table and optionally sort SKN submeshes to match the Riot SKN.
- Adapt animation BIN MaskData weights from a Riot animation BIN. Custom-only joints receive zero weight.
- Back up the files before editing (enabled by default).

![](https://i.postimg.cc/KzC0KgM0/screenshot-6.png)

## lemon3d
Tool to work with League 3d files.

1. fbx:
![](https://i.postimg.cc/q7bbTFMV/screenshot-8.png)

Convert League files to FBX and vice versa.

This tool mainly support `blender`, for maya please use the maya plugin.

Support: SKN, SKL, ANM. Todo: SCO, SCB, MAPGEO

2. maya:
![](https://i.postimg.cc/L6Ky2LRX/screenshot-9.png)

![](https://i.imgur.com/BWuIm1y.png)

`lol_maya` but rewritten, plugin for maya 2023+ with 3d.

Support: SKN, SKL, ANM, SCO, SCB, MAPGEO.


[Click here to read full document of lemon3d](src/LtMAO/lemon3d/README.md)

## texsmart
Convert League texture files.

![](https://i.postimg.cc/pXfsTrXB/screenshot-10.png)

## bnk_tool
Copy of `bnk-extract-GUI`, but extract `.wav` instead of `.ogg`.

![](https://i.postimg.cc/Dw55rNGJ/screenshot-11.png)

## wiwawe
Convert audio files.

![](https://i.postimg.cc/6Q3cYhVH/screenshot-12.png)

## winLT
Custom LtMAO-nxt Explorer context menu.

![](https://i.imgur.com/f3XIP4M.png)

**Important**: Clicking Set or Remove Explorer Contexts will request Windows administrator approval through UAC when needed. 

![](https://i.postimg.cc/W3qnPbHg/screenshot-13.png)

# Extra:
- [LeagueToolKit](https://github.com/LeagueToolkit/LeagueToolkit)
- [CDTB](https://github.com/CommunityDragon/CDTB)
- [ritobin](https://github.com/moonshadow565/ritobin)
- [Uvee](https://github.com/LeagueToolkit/Uvee)
- [Ritoddstex](https://github.com/Morilli/Ritoddstex)
- [bnk-extract-GUI](https://github.com/Morilli/bnk-extract-GUI)
