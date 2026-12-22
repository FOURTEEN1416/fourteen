package com.fourteen.aigirlfriend.dsh

/**
 * 插件宿主桥：SDK 卡片 / 表单 / 面板渲染与生命周期占位。
 *
 * 上游插件协议与示例：
 * - `third_party/dsh-go/sdk/plugin-kit/`
 * - `third_party/dsh-go/examples/`
 * - `third_party/operit/tools/toolpkg/`、`tools/compose_dsl/`
 */
class DshPluginHost {

    /** 已安装插件清单。骨架返回空列表，待插件注册表接入。 */
    fun listPlugins(): List<Map<String, Any>> = emptyList()
}
