import io

from PIL import Image, ImageOps

from .providers.base import GeneratedImage, ProviderError


LOCAL_WHITE_MODEL = "local-white-background"


def compose_white_background(source: bytes, size: int) -> GeneratedImage:
    with Image.open(io.BytesIO(source)) as image:
        if image.format != "PNG" or image.is_animated or image.width * image.height > 25_000_000:
            raise ProviderError(
                "TRANSPARENT_PRODUCT_REQUIRED", "请上传单帧、像素数不超过 2500 万的透明底商品 PNG。"
            )
        product = ImageOps.exif_transpose(image).convert("RGBA")
        alpha = product.getchannel("A")
        bounds = alpha.getbbox()
        if bounds is None or alpha.getextrema()[0] != 0:
            raise ProviderError(
                "TRANSPARENT_PRODUCT_REQUIRED", "请先抠出商品并上传透明底 PNG，再使用本地白底。"
            )
        product = product.crop(bounds)
        margin = round(size * 0.08)
        product.thumbnail((size - 2 * margin, size - 2 * margin), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (size, size), "white")
        position = ((size - product.width) // 2, (size - product.height) // 2)
        canvas.paste(product, position, product.getchannel("A"))
        buffer = io.BytesIO()
        profile = image.info.get("icc_profile")
        canvas.save(buffer, "PNG", **({"icc_profile": profile} if profile and image.mode in ("RGB", "RGBA") else {}))
    return GeneratedImage(buffer.getvalue(), "image/png")
