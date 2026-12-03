from django import template


register = template.Library()


@register.filter
def marketplace_image(image, width):
    return image.build_url(
        width=width,
        crop="scale",
        quality="auto",
        fetch_format="auto",
        secure=True,
    )
