# 水岸寻宝

本模块从早期钓鱼与寻宝合并版迁移，随项目以 GPL-3.0-only 提供源码。识别、布局计算与活动窗口控制已分离。模板用于本地识别，游戏图案及名称归各自权利人所有。

图鉴尺寸和剪影参考来源记录在 `catalog.json`，包括 [Mobi.gg](https://mobi.gg/en/tips/clash-of-critters-treasure-hunt/)、[游戏 Wiki](https://clashofcritters.wiki.gg/wiki/Treasure_Hunt) 和[社区计算器](https://github.com/ADJ-acent/ClashOfCritterTreasureHuntSolver)。参考资料中的图片名称仅标识素材来源，运行时不下载图片。

随包附带 15 个顶部清单剪影、5 个关卡标题掩码和 100 个局部格子模板。后者含旋转变体，方向依据见 `fragments.json`。顶部清单支持 11 种宝藏、7 类尺寸。部分图案只有特定部位或方向经过实机画面验证，未知碎片需要暂停挖掘。关卡号仅用于显示，不以关卡预设代替画面识别。

概率计算假设相容且不重叠的每个布局等可能，未验证游戏的随机生成规则。计算得到的 100% 取决于识别、尺寸和布局假设。请先通过仅观察模式核对画面。
