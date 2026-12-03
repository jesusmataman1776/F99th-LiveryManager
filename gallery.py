"""Bounded creator screenshots; canonical JPEG previews and thumbnails."""
import hashlib
import io
import re
import warnings
from pathlib import Path
from PIL import Image, ImageOps

from installer import PREVIEW_FOLDER as FOLDER
MAX_INPUT=12*1024**2
MAX_OUTPUT=4*1024**2
MAX_PIXELS=24_000_000

def normalize(raw):
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_INPUT:
        raise ValueError("Screenshot size limit")
    with warnings.catch_warnings():
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(raw)) as source:
            if source.format not in ("PNG","JPEG") or getattr(source,"n_frames",1)!=1:
                raise ValueError("Use a static PNG or JPEG screenshot")
            if source.width*source.height>MAX_PIXELS or source.width<64 or source.height<64:
                raise ValueError("Invalid screenshot dimensions")
            source.load()
            image=ImageOps.exif_transpose(source).convert("RGB")
    def encode(size,quality):
        img=image.copy()
        img.thumbnail(size,Image.Resampling.LANCZOS)
        # Create a new image to discard uploaded metadata.
        clean=Image.new("RGB",img.size)
        clean.paste(img)
        out=io.BytesIO()
        clean.save(out,format="JPEG",quality=quality,optimize=True)
        data=out.getvalue()
        if len(data)>MAX_OUTPUT:
            raise ValueError("Normalized preview exceeds limit")
        return data
    return encode((1920,1080),85),encode((480,270),78)

def creator_previews(paths):
    paths=list(paths)
    if not 1<=len(paths)<=5:
        raise ValueError("Select one primary and up to four additional screenshots")
    result=[]
    for path in paths:
        p=Path(path)
        if not p.is_file() or p.is_symlink() or (hasattr(p,"is_junction") and p.is_junction()):
            raise ValueError("Invalid screenshot file")
        with p.open("rb") as f:
            result.append(normalize(f.read(MAX_INPUT+1))[0])
    return result

def gallery_from_zip(z,root,output):
    prefix=root+"/"+FOLDER+"/"
    candidates=[i for i in z.infolist() if i.filename.casefold().startswith(prefix.casefold()) and not i.is_dir()]
    if len(candidates)>5:
        raise ValueError("Too many screenshots")
    result=[]
    for index,i in enumerate(sorted(candidates,key=lambda x:x.filename),1):
        expected=prefix+f"{index:02d}.jpg"
        if i.filename!=expected or i.file_size>MAX_INPUT:
            raise ValueError("Invalid screenshot sequence")
        with z.open(i) as f:
            raw=f.read(MAX_INPUT+1)
        full,thumb=normalize(raw)
        record={"index":index}
        for kind,data in (("full",full),("thumb",thumb)):
            name=f"{index:02d}-{kind}.jpg"
            with (output/name).open("xb") as f:
                f.write(data)
            record[kind]={"sha256":hashlib.sha256(data).hexdigest(),"size_bytes":len(data)}
        result.append(record)
    return result

def validate_previews(previews):
    if not isinstance(previews,list) or len(previews)>5:
        raise ValueError("Invalid preview list")
    for index,p in enumerate(previews,1):
        if not isinstance(p,dict) or set(p)!={"index","full","thumb"} or type(p["index"]) is not int or p["index"]!=index:
            raise ValueError("Invalid preview record")
        for kind in ("full","thumb"):
            v=p[kind]
            if (not isinstance(v,dict) or set(v)!={"sha256","size_bytes"}
                    or not isinstance(v["sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",v["sha256"])
                    or type(v["size_bytes"]) is not int or not 0<v["size_bytes"]<=MAX_OUTPUT):
                raise ValueError("Invalid preview checksum or size")
