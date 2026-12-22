"""内置 / 动态插件包目录。

内置适配器由 :mod:`plugin_kernel.builtins` 显式登记；放入本目录的额外子包会被
:meth:`Kernel.discover` 动态发现（模块需暴露 ``MANIFEST`` 与生命周期函数）。
"""
