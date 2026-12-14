import io
import unittest

from PIL import Image, ImageDraw

from app.promotion_layout import (
    compose_promotion, extract_promotion_layout, is_layout_only_update,
    product_cutout, promotion_background_prompt,
)


def png(image):
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


class PromotionLayoutTests(unittest.TestCase):
    def test_reference_price_and_unconfirmed_copy_never_flow_into_layout(self):
        text = (
            "生成一张 1:1 的电商促销主图。瓶身和盒子整体约占画面高度的 60%。"
            "画面外沿用细红色边框 #E4261B。底部约 22% 做促销信息区。"
            "画外主标题暂用「好物精选」。不要照抄参考图里的「双11」「298元」和满减规则。"
        )
        layout = extract_promotion_layout(text)
        self.assertEqual((layout.product_percent, layout.footer_percent), (60, 22))
        self.assertEqual(layout.title, "好物精选")
        self.assertEqual((layout.price, layout.activity), ("", ""))
        self.assertEqual(layout.border_color, "#E4261B")

    def test_main_title_and_activity_title_have_separate_slots(self):
        layout = extract_promotion_layout(
            "电商促销主图。主标题「好物精选」。活动标题「冬季新风尚」。价格用 89 元。"
        )
        self.assertEqual((layout.title, layout.activity, layout.price), ("好物精选", "冬季新风尚", "89 元"))

    def test_discount_percent_does_not_change_footer_height(self):
        layout = extract_promotion_layout("电商促销主图。底部促销区显示活动信息「首单直降40%」。")
        self.assertEqual((layout.footer_percent, layout.activity), (22, "首单直降40%"))

    def test_followup_background_change_reaches_the_provider(self):
        prefix = "继续修改图片 74ac890d-2022-4c6b-b389-c4360f2d95ea："
        self.assertIn("换成蓝色背景", promotion_background_prompt(prefix + "换成蓝色背景", True))
        self.assertNotIn("米白与香槟色", promotion_background_prompt("改成蓝色背景", True))
        self.assertTrue(is_layout_only_update(prefix + "商品占画面高度65%，保持原来的背景"))

    def test_layout_composition_uses_original_product_pixels_and_measurable_geometry(self):
        product = Image.new("RGBA", (160, 240))
        ImageDraw.Draw(product).rectangle((30, 30, 120, 210), fill="#105BBA")
        product = product_cutout(png(product))
        layout = extract_promotion_layout(
            "促销主图，商品占画面高度60%，底部促销区占22%，主标题「好物精选」"
        )
        background = Image.new("RGB", (600, 800), "#FCF1DC")
        composition = compose_promotion(layout, product, png(background), (600, 800))
        layers = {layer["id"]: layer for layer in composition.layers}
        self.assertEqual(layers["product"]["height"], 480)
        self.assertEqual(layers["footer"]["height"], 176)
        self.assertLessEqual(layers["product"]["y"] + 480, layers["footer"]["y"])
        self.assertEqual(layers["title"]["content"], "好物精选")
        self.assertEqual(composition.image.size, (600, 800))
        layer = layers["product"]
        self.assertEqual(composition.image.getpixel((layer["x"] + 10, layer["y"] + 10)), (16, 91, 186))
        self.assertEqual(composition.checks["product_percent"], 60)
        self.assertEqual(composition.checks["footer_percent"], 22)

    def test_edits_inherit_layout_and_enforce_compatible_sizes(self):
        first = extract_promotion_layout("促销主图，商品占画面高度60%，底部22%做促销信息区，主标题「好物精选」")
        changed = extract_promotion_layout("商品放大到画面高度75%，底部促销区缩小到15%", first)
        self.assertEqual((changed.product_percent, changed.footer_percent, changed.title), (75, 15, "好物精选"))
        with self.assertRaisesRegex(ValueError, "占比"):
            extract_promotion_layout("商品占画面高度85%，底部促销区保持22%", first)


if __name__ == "__main__":
    unittest.main()
