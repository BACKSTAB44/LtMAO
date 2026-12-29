import os.path
from . import lepath, tools, Ritoddstex

def dds2png(src):
    tools.Texconv.to_png(
        src=src,
        png=lepath.ext(src, '.dds', '.png')
    )

def png2dds(src):
    tools.Texconv.to_dds(
        src=src,
        dds=lepath.ext(src, '.png', '.dds')
    )

def dds2tex(src):
    Ritoddstex.dds2tex(src)

def tex2dds(src):
    Ritoddstex.tex2dds(src)

def make2x4x(src):
    from PIL import Image

    with Image.open(src) as img:
        basename = os.path.basename(src)
        dirname = os.path.dirname(src)
        width_2x = img.width // 2
        height_2x = img.height // 2
        file_2x = lepath.join(dirname, '2x_'+basename)
        width_4x = img.width // 4
        height_4x = img.height // 4
        file_4x = lepath.join(dirname, '4x_'+basename)
    if not os.path.exists(file_2x):
        tools.Texconv.resize_dds(
            src=src,
            dst=file_2x, width=width_2x, height=height_2x
        )
    if not os.path.exists(file_4x):
        tools.Texconv.resize_dds(
            src=src,
            dst=file_4x, width=width_4x, height=height_4x
        )