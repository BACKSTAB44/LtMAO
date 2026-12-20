# LtMAO-ritobin-update

# Installation
1. Download: [LtMAO-ritobin-update.zip](https://github.com/BACKSTAB44/LtMAO/archive/refs/heads/ritobin-update.zip)
2. Extract: `LtMAO-ritobin-update.zip`
3. Run `start.bat`

# Updates
1. LtMAO always checks for latest version when you open the app. If there is a newer version, the app will display update message in title bar.
2. To fully update: re-download the whole app from github and extract it to same location.
3. To lazily update LtMAO: press "Redownload LtMAO" button from setting page. This is not recommended but if it works, it works.

# Documentation
## Shortcut
1. Launch shortcut: When running the app for first time, a `LtMAO.lnk` (shortcut file) will be created in same folder as `start.bat`.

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
    - Custom Hashes are used by LtMAO functions such as ritobin and wad_tool.
    - Custom Hashes = CDTB Hashes + Extracted Hashes + User Manually Added Hashes

`hash_helper` also has generate wad & bin hash tool. Those generated hashes can be added to Custom Hashes with buttons.

## mask_viewer
Edit MaskData's weights inside animation BINs.

![](https://i.postimg.cc/TPY7BxxJ/screenshot-2.png)

## bumpath
Rebuild asset paths referenced by selected BIN files and copy the referenced assets into a prefixed output tree.

1. Add one or more source folders, or drag and drop them into the page.
2. Select the source BIN files to scan. The tree shows referenced files and linked BIN dependencies, including missing files.
3. Select BIN entries to change their output prefix (default: `bum`).
4. Choose an output folder and run **Bum**.

Options:
- **Show Missing Files Only** filters the scan tree to unresolved references.
- **Ignore Missing Files** allows output even when some referenced assets are absent.
- **Combine Linked BINs to Source BINs** merges the scanned linked BIN entries into their source BIN.

## wad_tool
Simple tool to unpack, pack WAD files.

Can bulk unpack multiple WADs into same output with filter. 

![](https://i.postimg.cc/qRNmMGzt/screenshot-5.png)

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
Custom LtMAO explorer context menu.

![](https://i.imgur.com/f3XIP4M.png)

**Important**: Clicking Set or Remove Explorer Contexts will request Windows administrator approval through UAC when needed. 

![](https://i.postimg.cc/W3qnPbHg/screenshot-13.png)

# Extra:
- [LeagueToolKit](https://github.com/LeagueToolkit/LeagueToolkit)
- [CDTB](https://github.com/CommunityDragon/CDTB)
- [ritobin](https://github.com/moonshadow565/ritobin)
- [Hacksaw](https://github.com/TheMartynasXS/Hacksaw)
- [Uvee](https://github.com/LeagueToolkit/Uvee)
- [Ritoddstex](https://github.com/Morilli/Ritoddstex)
- [bnk-extract-GUI](https://github.com/Morilli/bnk-extract-GUI)
