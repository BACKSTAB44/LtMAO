# LtMAO-nxt
League modding tools. LtMAO-hai but faster and more up-to-date.
![](https://i.postimg.cc/JtVBFjR1/screenshot-0.png)

# Installation
1. Download: [LtMAO-nxt.zip](https://github.com/BACKSTAB44/LtMAO/archive/refs/heads/nxt.zip)
2. Extract: `LtMAO-nxt.zip`
3. Run `LtMAO-nxt/start.bat`

# Updates
1. LtMAO-nxt automatically checks for updates when you launch it and notifies you when a new version is available.
2. Choose **Update now** to download and install the update. LtMAO will restart when the update is ready.
3. To update automatically without a prompt, enable **Update automatically** in Settings.

# Documentation
## Shortcut
1. Launch shortcut: When running the app for first time, a `LtMAO.lnk` (shortcut file) will be created in same folder as `start.bat`.

![](https://i.imgur.com/5eIWMKJ.png)

2. Desktop shortcut: Can be created in setting tab.

## hash_helper

![](https://i.postimg.cc/59HRs6Wn/screenshot-1.png)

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
    - Custom Hashes = User Manually Added Hashes.

`hash_helper` also has generate wad & bin hash tool. Those generated hashes can be added to Custom Hashes with buttons.

## mask_viewer
Edit MaskData's weights inside animation BINs.

![](https://i.postimg.cc/nLzkMPH0/screenshot-2.png)

## hapiBin

An app with multiple functions related to BIN file.

![](https://i.postimg.cc/TPw9h4Rt/screenshot-3.png)

## bumpath

Tool used for repathing League mods.

![](https://i.postimg.cc/3wRBWcKV/screenshot-4.png)

## wad_tool
Simple tool to unpack, pack WAD files.

Can bulk unpack multiple WADs into same output with filter. 

![](https://i.postimg.cc/wBGkNQv2/screenshot-5.png)

## sborf
Fix skin based on rito files: moonwalk animations, layering animations,...

Can also adapt your custom animation bin MaskData base on riot original files.

![](https://i.postimg.cc/YSsxFz0H/screenshot-6.png)

## lemon3d
Tool to work with League 3d files.

1. fbx:
![](https://i.postimg.cc/mr5S9ykZ/screenshot-7.png)

Convert League files to FBX and vice versa.

This tool mainly support `blender`, for maya please use the maya plugin.

Support: SKN, SKL, ANM. Todo: SCO, SCB, MAPGEO

2. maya:
![](https://i.postimg.cc/g0TKhHjr/screenshot-8.png)

![](https://i.imgur.com/BWuIm1y.png)

`lol_maya` but rewritten, plugin for maya 2023+ with 3d.

Support: SKN, SKL, ANM, SCO, SCB, MAPGEO.


[Click here to read full document of lemon3d](src/LtMAO/lemon3d/README.md)

## texsmart
Convert League texture files.

![](https://i.postimg.cc/ZRvxxvvb/screenshot-9.png)

## troygrade
Preview and convert Troybin files.

![](https://i.postimg.cc/V60WW00J/screenshot-10.png)

## bnk_tool
Copy of `bnk-extract-GUI`, but extract `.wav` instead of `.ogg` and is able to parse old bnks.

![](https://i.postimg.cc/SsYffYYM/screenshot-11.png)

## wiwawe
Convert audio files.

![](https://i.postimg.cc/0QK00KKf/screenshot-12.png)

## winLT
Custom LtMAO Explorer context menu.

![](https://i.imgur.com/f3XIP4M.png)

![](https://i.postimg.cc/8c8BKkLL/screenshot-13.png)

# Extra:
- [LeagueToolKit](https://github.com/LeagueToolkit/LeagueToolkit)
- [Ritoshark](https://github.com/RitoShark)
- [CDTB](https://github.com/CommunityDragon/CDTB)
- [ritobin](https://github.com/moonshadow565/ritobin)
- [Uvee](https://github.com/LeagueToolkit/Uvee)
- [Ritoddstex](https://github.com/Morilli/Ritoddstex)
- [bnk-extract-GUI](https://github.com/Morilli/bnk-extract-GUI)
