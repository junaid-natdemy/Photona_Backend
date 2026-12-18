import io
import os
from PIL import Image, ImageOps


def compress_image_bytes(img_bytes: bytes, filename: str, compression_percentage: int) -> bytes:
    """
    Scale image dimensions proportionally by compression_percentage (1-100) while preserving EXIF
    orientation and ICC profile, matching Photona-Trail's production compression pipeline.
    100 means no scaling/compression (original bytes returned untouched).
    """
    if not compression_percentage or compression_percentage >= 100:
        return img_bytes

    try:
        with Image.open(io.BytesIO(img_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            icc_profile = img.info.get("icc_profile")

            scale_factor = max(0.1, min(1.0, float(compression_percentage) / 100.0))
            new_width = max(1, int(img.width * scale_factor))
            new_height = max(1, int(img.height * scale_factor))

            if new_width < img.width and new_height < img.height:
                img = img.resize((new_width, new_height), Image.Resampling.BILINEAR)

            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")

            ext = os.path.splitext(filename)[1].lower()
            fmt = "WEBP" if ext == ".webp" else "JPEG"

            out_io = io.BytesIO()
            save_kwargs = {"format": fmt, "quality": 88}
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile
            img.save(out_io, **save_kwargs)
            return out_io.getvalue()
    except Exception:
        return img_bytes


def apply_watermark_bytes(img_bytes: bytes, filename: str, event) -> bytes:
    """
    Burn event watermark (text or logo image) into downloaded bytes when watermark_enabled is True.
    Original stored photo in S3/media remains untouched.
    """
    if not event or not getattr(event, "watermark_enabled", False):
        return img_bytes

    try:
        from PIL import ImageDraw, ImageFont

        with Image.open(io.BytesIO(img_bytes)) as base:
            base = ImageOps.exif_transpose(base).convert("RGBA")
            bw, bh = base.size
            overlay = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))

            opacity = max(10, min(100, int(getattr(event, "watermark_opacity", 75) or 75)))
            alpha = int(255 * (opacity / 100.0))
            size_pct = max(10, min(60, int(getattr(event, "watermark_size", 25) or 25)))
            position = getattr(event, "watermark_position", "bottom-right") or "bottom-right"
            margin = max(16, int(min(bw, bh) * 0.03))

            wm_w, wm_h = 0, 0
            wm_img = None
            wm_type = getattr(event, "watermark_type", "text") or "text"

            if wm_type == "image" and getattr(event, "watermark_image", None):
                try:
                    event.watermark_image.open("rb")
                    wm_raw = event.watermark_image.read()
                    event.watermark_image.close()
                    with Image.open(io.BytesIO(wm_raw)) as logo:
                        logo = logo.convert("RGBA")
                        target_w = max(40, int(bw * (size_pct / 100.0)))
                        ratio = target_w / float(max(1, logo.width))
                        target_h = max(20, int(logo.height * ratio))
                        wm_img = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
                        # Apply opacity to logo alpha channel
                        r, g, b, a = wm_img.split()
                        a = a.point(lambda px: int(px * (opacity / 100.0)))
                        wm_img = Image.merge("RGBA", (r, g, b, a))
                        wm_w, wm_h = wm_img.size
                except Exception:
                    wm_img = None

            if wm_img is not None:
                x, y = _calc_wm_xy(bw, bh, wm_w, wm_h, position, margin)
                overlay.paste(wm_img, (x, y), wm_img)
            else:
                text = (getattr(event, "watermark_text", None) or event.name or "Photona").strip()
                font_size = max(16, int(min(bw, bh) * (size_pct / 350.0)))
                try:
                    font = ImageFont.truetype("Arial.ttf", font_size)
                except Exception:
                    font = ImageFont.load_default()
                draw = ImageDraw.Draw(overlay)
                bbox = draw.textbbox((0, 0), text, font=font)
                tw = bbox[2] - bbox[0]
                th = bbox[3] - bbox[1]
                x, y = _calc_wm_xy(bw, bh, tw, th, position, margin)
                # Subtle dark shadow + crisp white text
                draw.text((x + 2, y + 2), text, font=font, fill=(0, 0, 0, int(alpha * 0.55)))
                draw.text((x, y), text, font=font, fill=(255, 255, 255, alpha))

            combined = Image.alpha_composite(base, overlay).convert("RGB")
            ext = os.path.splitext(filename)[1].lower()
            fmt = "WEBP" if ext == ".webp" else "JPEG"
            out_io = io.BytesIO()
            combined.save(out_io, format=fmt, quality=90)
            return out_io.getvalue()
    except Exception:
        return img_bytes


def _calc_wm_xy(bw: int, bh: int, ww: int, wh: int, position: str, margin: int):
    parts = position.split("-")
    v_pos = parts[0] if len(parts) >= 1 else "bottom"
    h_pos = parts[1] if len(parts) >= 2 else (parts[0] if parts[0] == "center" else "right")

    if h_pos == "left":
        x = margin
    elif h_pos == "center":
        x = max(0, (bw - ww) // 2)
    else:
        x = max(0, bw - ww - margin)

    if v_pos == "top":
        y = margin
    elif v_pos == "center":
        y = max(0, (bh - wh) // 2)
    else:
        y = max(0, bh - wh - margin)

    return x, y
