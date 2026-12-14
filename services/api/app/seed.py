from .domain import SkillManifest


def _schema(required=()):
    properties = {
        "productImages": {"type": "array", "items": {"type": "string"}},
        "description": {"type": "string"},
        "ratio": {"type": "string"},
        "platform": {"type": "string"},
    }
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
    }


def build_skills():
    specs = (
        ("listing-images", "商品套图", "image", "生成多场景电商主图", "image.generate", 2.4),
        ("a-plus-detail", "A+详情页", "image", "生成电商详情页模块", "image.generate", 3.2),
        ("sku-variants", "SKU变体", "image", "批量生成多规格商品图", "image.edit", 1.8),
        ("virtual-try-on", "模特试穿", "image", "生成模特穿着效果", "image.tryon", 3.8),
        ("commerce-video", "带货短视频", "video", "生成云端营销视频", "video.generate", 18.0),
        ("product-feature-video", "产品特写视频", "video", "生成产品细节视频", "video.generate", 14.0),
        ("selling-point-analysis", "卖点分析", "analysis", "提炼商品卖点与人群", "text.analyze", 0.2),
        ("white-background", "白底精修", "image", "输出平台规范白底图", "image.edit", 1.2),
        ("reference-remix", "参考图复刻", "image", "参考构图生成新商品图", "image.generate", 2.8),
        ("product-scene", "商品场景图", "image", "生成品牌一致的场景图", "image.generate", 2.5),
        ("product-copy", "商品文案", "analysis", "生成多平台商品文案", "text.generate", 0.3),
        ("video-storyboard", "视频分镜", "video", "生成带货脚本与分镜", "text.generate", 0.5),
    )
    return tuple(
        SkillManifest(
            id=skill_id,
            name=name,
            version="1.0.0",
            category=category,
            description=description,
            input_schema=_schema(("productImages",) if category != "analysis" else ("description",)),
            output_schema={"type": "object", "properties": {"artifacts": {"type": "array"}}},
            required_capabilities=(capability,),
            estimated_cost=cost,
        )
        for skill_id, name, category, description, capability, cost in specs
    )


REVIEW_ITEMS = (
    {
        "id": "review-1",
        "title": "春季内衣A+详情页",
        "skillName": "A+详情页",
        "submittedAt": "今天 10:36",
        "thumbnail": "/samples/lingerie.png",
    },
    {
        "id": "review-2",
        "title": "洁面乳商品套图",
        "skillName": "商品套图",
        "submittedAt": "今天 09:58",
        "thumbnail": "/samples/cleanser.png",
    },
    {
        "id": "review-3",
        "title": "运动卫衣SKU变体",
        "skillName": "SKU变体",
        "submittedAt": "昨天 18:27",
        "thumbnail": "/samples/hoodie.png",
    },
    {
        "id": "review-4",
        "title": "耳机产品特写视频",
        "skillName": "产品特写视频",
        "submittedAt": "昨天 16:03",
        "thumbnail": "/samples/headphones.png",
    },
)

