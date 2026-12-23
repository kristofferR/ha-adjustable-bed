"""Ask for the user code in Repairs once the mattress refuses the saved one."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from ...profiles.ibedflex import CONF_USER_CODE, valid_code
from .code import save_code


class UserCodeRepairFlow(RepairsFlow):
    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_missing")
        errors: dict[str, str] = {}
        # RepairsFlowManager passes {"issue_id": ...} to the first step.
        if user_input is not None and CONF_USER_CODE in user_input:
            code = user_input[CONF_USER_CODE]
            if not valid_code(code):
                errors[CONF_USER_CODE] = "invalid_pin"
            elif save_code(self.hass, entry, code):
                return self.async_create_entry(data={})
            else:
                return self.async_abort(reason="entry_missing")
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USER_CODE): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
            description_placeholders={"name": entry.title},
        )
