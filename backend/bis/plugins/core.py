"""Базовый плагин: встроенные инструменты и агенты платформы."""

from __future__ import annotations

from bis import __version__
from bis.agents.base import Agent, Tool
from bis.plugins.sdk import Plugin, PluginManifest


class CorePlugin(Plugin):
    manifest = PluginManifest(
        name="core",
        version=__version__,
        title="Ядро BIS",
        description="База знаний, реестры, документы; агенты: Нормоконтроль, Секретарь, ПТО, Договорной, "
        "Контроль исполнения, Контроль работ, Материалы, Закрытие работ, Помощник.",
        permissions=["*"],
    )

    def tools(self) -> list[Tool]:
        from bis.agents.builtin_tools import BUILTIN_TOOLS
        from bis.agents.tools_authoring import AUTHORING_TOOLS
        from bis.agents.tools_control import CONTROL_TOOLS
        from bis.agents.tools_facts import FACT_TOOLS
        from bis.agents.tools_id import ID_TOOLS
        from bis.agents.tools_pd import PD_TOOLS
        from bis.agents.tools_project_reading import PROJECT_READING_TOOLS
        from bis.agents.tools_works import WORKS_TOOLS

        return [*BUILTIN_TOOLS, *AUTHORING_TOOLS, *CONTROL_TOOLS, *WORKS_TOOLS, *PD_TOOLS, *ID_TOOLS, *FACT_TOOLS, *PROJECT_READING_TOOLS]

    def agents(self) -> list[Agent]:
        from dataclasses import replace

        from bis.agents.builtin_agents import BUILTIN_AGENTS

        # Every specialist can inspect related records and sources; write tools stay specialized.
        return [replace(a, tools=list(dict.fromkeys([*a.tools, "*read", "delegate_to_agent",
                *(["create_document_draft", "create_letter_draft", "revise_letter_draft"]
                  if a.name in ("assistant", "secretary", "pto") else []),
                *(["prepare_executive_package"] if a.name == "pto" else [])])))
                for a in BUILTIN_AGENTS]
