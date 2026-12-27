# SPDX-License-Identifier: MIT
"""Register a prepared front/profile/back drawing against its original reference set."""
from __future__ import annotations
import json
import math
from pathlib import Path
from statistics import median

from .store import digest, dump

VIEWS = ("front", "side", "back")
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".avif"}


def commands(subs):
    p = subs.add_parser("ortho", allow_abbrev=False,
                        help="Separate and align a prepared orthographic turnaround",
                        description="Prepare a consistent turnaround from the original photos first. "
                        "This command checks spacing, aligns and records provenance. It cannot undo perspective.")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sheet", help="Unlabelled front / profile / back on a clean background")
    mode.add_argument("--front", help="Separate prepared front, requires --side and --back")
    p.add_argument("--side")
    p.add_argument("--back")
    p.add_argument("--cuts", nargs=2, type=int, metavar=("X1", "X2"),
                   help="Explicit vertical boundaries in pixels on the upright sheet")
    p.add_argument("--side-view", choices=("left", "right"), default="left",
                   help="Blender view matching the provided side. No horizontal mirroring.")
    p.add_argument("--height", type=int, default=1536, help="Crown-to-sole output pixels, 256 to 4096")
    p.add_argument("--portable",action="store_true",help="Bind inputs relative to the parent of the view folder")
    p.add_argument("--sources", required=True, help="Original reference image directory")
    p.add_argument("--output", required=True, help="New destination directory")


def _read(path):
    from PIL import Image, ImageChops, ImageFilter, ImageOps
    try:
        with Image.open(path) as raw:
            if raw.width * raw.height > 32_000_000 or getattr(raw, "is_animated", False):
                raise ValueError("Provide a still image up to 32 megapixels")
            image = ImageOps.exif_transpose(raw).convert("RGBA")
    except Image.DecompressionBombError as exc:
        raise ValueError("Provide a smaller input image") from exc
    w,h = image.size
    edge = [image.getpixel((x,y)) for x in range(w) for y in (0,h-1)]
    edge.extend(image.getpixel((x,y)) for y in range(h) for x in (0,w-1))
    bg = tuple(round(median(channel)) for channel in zip(*edge))
    if bg[3] < 32:
        signal = image.getchannel("A")
        threshold = 64
        bg = (0,0,0,0)
    else:
        bg = bg[:3]+(255,)
        flat = Image.new("RGBA", image.size, bg)
        image = Image.alpha_composite(flat, image)
        r,g,b,_ = ImageChops.difference(image,flat).split()
        signal = ImageChops.lighter(r,ImageChops.lighter(g,b))
        threshold = 24
    mask = signal.point(lambda v: 255 if v >= threshold else 0).filter(ImageFilter.MedianFilter(3))
    if not mask.getbbox():
        raise ValueError(f"Blank image: {path.name}")
    return image, mask, bg


def _gaps(mask, cuts):
    """Only use blank columns. Thirds locate each separator, they are not the crop lines."""
    columns = mask.getprojection()[0]
    w = len(columns)
    if cuts:
        if not 0 < cuts[0] < cuts[1] < w or any(columns[c-1] or columns[c] for c in cuts):
            raise ValueError("--cuts must be increasing pixel positions inside two clear gaps")
        return cuts
    separators = []
    x = 0
    while x<w:
        if columns[x]:
            x+=1
            continue
        start = x
        while x<w and not columns[x]:
            x+=1
        if start and x<w and x-start>=max(2,round(.004*w)):
            separators.append((start+x)//2)
    if len(separators)!=2:
        raise ValueError("Expected three separated figures. Supply --cuts X1 X2 in empty gaps, "
                         "a clean turnaround sheet or three separate views.")
    return separators


def _region(mask, view, offset):
    from PIL import Image
    from .turnaround import _align, _H
    box = mask.getbbox()
    if not box:
        raise ValueError(f"Missing {view} silhouette")
    x0,y0,x1,y1 = box
    if not x0 or not y0 or x1==mask.width or y1==mask.height:
        raise ValueError(f"{view} touches an edge. Leave clean margins around each complete figure.")
    w,h = x1-x0,y1-y0
    if h<96 or not .045<=w/h<=1.4:
        raise ValueError(f"Expected an upright full-length {view} figure at least 96 px high")
    normalized = mask.crop(box).resize((round(_H*w/h),_H), Image.Resampling.NEAREST)
    info = {}
    try:
        aligned = _align(normalized,info)
    except ValueError as exc:
        raise ValueError(f"{view}: {exc}") from exc
    info["source_bbox"] = [x0+offset,y0,x1+offset,y1]
    return info,aligned


def _proof(images, side_view, padding, height):
    from PIL import Image, ImageDraw
    im = images["front"]
    scale = min(1., 900/im.height, 720/im.width)
    w,h = round(im.width*scale),round(im.height*scale)
    sheet = Image.new("RGB", (3*w+60,h+48), "#f1f4f7")
    draw = ImageDraw.Draw(sheet)
    for i,view in enumerate(VIEWS):
        x = 40+i*w
        panel = images[view].resize((w,h),Image.Resampling.LANCZOS)
        sheet.paste(panel,(x,30),panel)
        label = f"SIDE ({side_view.upper()})" if view=="side" else view.upper()
        draw.text((x+w//2-16,9),label,fill="#233d50")
        for y in range(30,30+h,12):
            draw.line((x+w//2,y,x+w//2,y+3),fill="#7196ab")
    for i in range(11):
        y = 30+round((padding+i*height/10)*h/im.height)
        draw.text((4,y-6),f"{i*10}%",fill="#233d50")
        col = "#116a71" if i in (0,10) else "#6b9ca2"
        for x in range(37,3*w+40,10):
            draw.line((x,y,x+(9 if i in (0,10) else 3),y),fill=col)
    return sheet


def _inputs(args):
    if args.sheet:
        if args.side or args.back:
            raise ValueError("Use --sheet or --front --side --back, not both")
        items = {"sheet":args.sheet}
    else:
        if args.cuts or not args.side or not args.back:
            raise ValueError("Provide --front --side --back together. --cuts requires --sheet.")
        items = {view:getattr(args,view) for view in VIEWS}
    paths = {key:Path(p).expanduser().resolve() for key,p in items.items()}
    if len(set(paths.values()))!=len(paths) or any(not p.is_file() for p in paths.values()):
        raise ValueError("Expected distinct existing input files")
    return paths


def _sources(root):
    if not root.is_dir():
        raise ValueError("--sources must be a directory of original references")
    files = {p.relative_to(root).as_posix():digest(p) for p in sorted(root.rglob("*"))
             if p.is_file() and p.suffix.lower() in IMAGE_TYPES and p.resolve().is_relative_to(root)}
    if not files:
        raise ValueError("No original reference images in --sources")
    return files


def prepare(args):
    if not 256<=args.height<=4096:
        raise ValueError("Expected --height in [256,4096]")
    paths = _inputs(args)
    output = Path(args.output).expanduser().resolve()
    if output.exists():
        raise ValueError("Use a new --output directory. Existing data is never replaced.")
    source_dir = Path(args.sources).expanduser().resolve()
    portable=getattr(args,"portable",False)
    if portable and any(not p.is_relative_to(output.parent) for p in (source_dir,*paths.values())):
        raise ValueError("Portable references must be in the same project tree as the views")
    sources = _sources(source_dir)
    inputs = {str(p):digest(p) for p in paths.values()}
    if args.sheet and set(sources.values())==set(inputs.values()):
        raise ValueError("Provide the original reference images separately from the derived sheet")
    from PIL import Image
    info, regions, masks, warnings = {}, {}, {}, []
    cuts = None
    for name,path in paths.items():
        image,mask,bg = _read(path)
        if name=="sheet":
            cuts = _gaps(mask,args.cuts)
            bounds = [0,*cuts,image.width]
            panels = list(zip(VIEWS,bounds,bounds[1:]))
        else:
            panels = [(name,0,image.width)]
        for view,a,b in panels:
            data,masks[view] = _region(mask.crop((a,0,b,mask.height)),view,a)
            crop = image.crop(data["source_bbox"])
            factor = args.height/crop.height
            width = round(crop.width*factor)
            axis = round(data["axis_from_left"]*args.height)
            data.update(input=name,source_size=list(image.size),scale=factor)
            info[view] = data
            regions[view] = (crop,bg,width,axis)
            if factor>2:
                warnings.append(f"{view} 放大超过两倍，像素增加不代表原图细节增加。")
    if masks["front"]==masks["side"]==masks["back"]:
        raise ValueError("Three identical silhouettes cannot establish the three required views")
    if masks["side"] in (masks["front"], masks["back"]):
        warnings.append("侧面与正面或背面轮廓相同，须重新确认方向。")
    heights = [r[0].height for r in regions.values()]
    if max(heights)>1.05*min(heights):
        warnings.append("输入人物的像素高度差超过 5%，请核查透视、头顶、鞋底和姿态。")
    widths = [regions[k][2] for k in ("front","back")]
    if max(widths)>1.1*min(widths):
        warnings.append("正背归一宽度差超过 10%，请核查手臂位置、披风和遮挡。")
    pad = math.ceil(.04*args.height)
    mid = max(max(axis,w-axis) for _,_,w,axis in regions.values())+pad
    size = (mid*2,args.height+pad*2)
    images = {}
    for view,(crop,bg,w,axis) in regions.items():
        canvas = Image.new("RGBA",size,bg)
        x = mid-axis
        canvas.paste(crop.resize((w,args.height),Image.Resampling.LANCZOS),(x,pad))
        images[view] = canvas
        info[view]["normalized_bbox"] = [x,pad,x+w,pad+args.height]
    proof = _proof(images,args.side_view,pad,args.height)
    if inputs!={str(p):digest(p) for p in paths.values()} or sources!=_sources(source_dir):
        raise ValueError("References changed during processing. Check inputs and try again.")
    output.mkdir(parents=True,exist_ok=False)
    for name,img in {**images,"alignment":proof}.items():
        with (output/f"{name}.png").open("xb") as handle:
            img.save(handle,"PNG")
    report = dict(side_view=args.side_view, source_dir=str(source_dir),sources=sources,inputs=inputs,
                  views=info, cuts=cuts, canvas=list(size), height=args.height,center_x=mid,
                  outputs={k:digest(output/f"{k}.png") for k in VIEWS},
                  alignment_sha256=digest(output/"alignment.png"),warnings=warnings,
                  requires_visual_review=True,
                  inferences=["仅执行视图分离、平移和等比缩放，不能从单张透视照片恢复真实正交投影。",
                              "转绘和遮挡补全属于推断。建模前对照原始参考核实人物、服装、正侧背方向、姿态及关键高度。",
                              "缺失或冲突时先查找同一版本的可靠参考，仍无法确认时向用户索取。最终还原度以原图为准。"])
    if portable:
        report["path_base"]="view_parent"
        report["source_dir"]=source_dir.relative_to(output.parent).as_posix()
        report["inputs"]={Path(k).relative_to(output.parent).as_posix():v for k,v in inputs.items()}
    dump(output/"ortho.json",report)
    return report


def execute(args):
    try:
        report = prepare(args)
    except ImportError as exc:
        raise ValueError("Install Pillow >= 9.1 for turnaround registration") from exc
    folder = Path(args.output).expanduser().resolve()
    print(json.dumps(dict(status="needs_visual_review",report=str(folder/"ortho.json"),
                          preview=str(folder/"alignment.png"),side_view=report["side_view"],
                          views={v:str(folder/f"{v}.png") for v in VIEWS},
                          warnings=report["warnings"],inferences=report["inferences"]),
                     ensure_ascii=False,indent=2))
    return 0
