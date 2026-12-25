"""可扩展测试宏与插件接口导出。"""

from .macro_runner import MacroRecipe, MacroRunReport, MacroStep, builtin_macros, run_macro_recipe

__all__ = ["MacroRecipe", "MacroRunReport", "MacroStep", "builtin_macros", "run_macro_recipe"]
