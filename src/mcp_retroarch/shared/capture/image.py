import base64

import mcp.types as types


def png_image_content(data: bytes) -> types.ImageContent:
    """One inline PNG content block from a captured image's raw bytes."""
    return types.ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")
