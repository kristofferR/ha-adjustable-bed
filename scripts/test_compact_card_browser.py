# /// script
# dependencies = ["playwright"]
# ///
"""Exercise the shipped card in Chromium with fake HA state and recorded services.

Run after bun run check:
  uv run --no-project scripts/test_compact_card_browser.py
Set CHROMIUM_PATH if Chromium is not installed on PATH or by Playwright.
No real Home Assistant connection or device commands are used.
"""

import asyncio
import json
import os
import shutil
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "custom_components/adjustable_bed/frontend/dist/adjustable-bed-card.js"
# Where each entity sits in the card, as the integration publishes it.
PLACEMENTS = ROOT / "tests/fixtures/card_placements.json"
# Give the fake entities those placements whenever a card or editor gets hass.
PLACE = """placements => {
  const place = hass => {
    for (const [id, entry] of Object.entries(hass?.entities ?? {})) {
      if (entry.platform !== 'adjustable_bed' || !hass.states) continue;
      const domain = id.split('.')[0], key = entry.translation_key;
      const placement = placements[domain + ':' + key] ?? (domain === 'cover'
        ? {card_section: 'motors', card_motor: key} : undefined);
      const state = hass.states[id];
      if (!placement) continue;
      if (!state) hass.states[id] = {entity_id: id, state: 'unknown', attributes: {...placement},
        last_changed: '', last_updated: ''};
      else if (state.attributes?.card_section === undefined)
        state.attributes = {...placement, ...state.attributes};
    }
    return hass;
  };
  for (const name of ['adjustable-bed-card', 'adjustable-bed-card-editor']) {
    const prototype = customElements.get(name).prototype;
    const accessor = Object.getOwnPropertyDescriptor(prototype, 'hass');
    Object.defineProperty(prototype, 'hass', {...accessor, set(value) {
      accessor.set.call(this, place(value));
    }});
  }
}"""
BOOT = """
customElements.define('ha-card', class extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'}).innerHTML='<style>:host{display:block;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:12px}</style><slot></slot>';}
});
customElements.define('ha-icon', class extends HTMLElement {
  static get observedAttributes(){return ['icon'];}
  connectedCallback(){this.setAttribute('aria-hidden','true');this.attributeChangedCallback();}
  attributeChangedCallback(){const name=this.getAttribute('icon')||'';this.textContent=name.includes('up')?'↑':name.includes('down')?'↓':name.includes('stop')?'■':name.includes('open-in-new')?'↗':'▱';this.style.cssText='display:inline-flex;align-items:center;justify-content:center;width:var(--mdc-icon-size,24px);height:var(--mdc-icon-size,24px);font-size:19px;line-height:1';}
});
customElements.define('ha-state-icon', class extends HTMLElement {
  set hass(value) {}
  set stateObj(value) {
    this.setAttribute('aria-hidden','true');
    this.style.cssText='display:inline-flex;width:var(--mdc-icon-size,24px);height:var(--mdc-icon-size,24px);align-items:center;justify-content:center';
    this.innerHTML='<svg viewBox="0 0 24 24" width="100%" height="100%" fill="currentColor"><path d="M3 5h2v10h16v-4H7V9h12a4 4 0 014 4v7h-2v-3H5v3H3V5m4 1h6v2H7z"/></svg>';
  }
});
window.calls = [];
window.hass = { entities: {}, devices: {}, states: {}, language: 'en',
  locale: {language: 'en'}, themes: {},
  formatEntityName: (stateObj) => hass.entities[stateObj.entity_id]?.name || stateObj.entity_id,
  callService: (domain, service, data) => {
    calls.push({domain, service, ...data});
    if (service === 'open_cover' || data.entity_id.endsWith('_up')) return new Promise(() => {});
    return Promise.resolve();
  }
};
for (const [id, name] of [['pair','Bed'], ['left','Bed Left'], ['right','Bed Right']]) {
  hass.devices[id] = {id, name, ...(id === 'pair' ? {} : {parent_device_id:'pair'})};
  const add = (domain,key,state,attrs={}) => {
    const entity_id = `${domain}.${id}_${key}`;
    const entityName = key==='preset_flat'?'Flat':key==='preset_memory_1'?'Sit':key;
    hass.entities[entity_id] = {entity_id, device_id:id, translation_key:key, platform:'adjustable_bed', name:entityName};
    hass.states[entity_id] = {entity_id, state, attributes:{...(id === 'pair' ? {} : {bed_side:id}), ...attrs}, last_changed:'', last_updated:''};
  };
  if (id !== 'pair') add('binary_sensor','ble_connection','off',{state_detail:'idle'});
  add('button','stop','unknown'); add('button','preset_flat','unknown');
  add('button','preset_memory_1','unknown'); add('button','program_memory_2','unknown');
  for (const motor of ['back','legs']) {
    if (id === 'pair') { add('button',`${motor}_up`,'unknown'); add('button',`${motor}_down`,'unknown'); }
    else { add('cover',motor,'open'); add('number',`${motor}_position`,motor==='back'?(id==='left'?'38':'16'):'10',{unit_of_measurement:'°'}); }
  }
}
window.card=document.createElement('adjustable-bed-card');
window.base={type:'custom:adjustable-bed-card',device_id:'pair',layout:'compact',navigation_path:'/dashboard/bed'};
card.hass=hass;card.setConfig(base);document.querySelector('main').append(card);
window.configure=async (config={})=>{card.setConfig({...base,...config});await card.updateComplete;};
"""
# Graphic labels as text; a stacked name and value are joined by a space.
LABELS = "els=>els.map(e=>e.children.length?[...e.children].map(t=>t.textContent).join(' '):e.textContent)"
# The computed stroke and fill of each panel's first surface.
SURFACES = """els=>els.map(e=>{const s=getComputedStyle(e.querySelector('.bed-surface'));
  return [e.getAttribute('class'),s.strokeDasharray,s.fillOpacity];})"""
HTML = """<style>
body{background:#141719;color:#e8eaed;font:16px system-ui;margin:24px}
main{width:320px;max-width:100%}ha-card{display:block;border:1px solid #3a4045;border-radius:12px;background:#222629}
:root{--primary-text-color:#e8eaed;--secondary-text-color:#acb5be;--primary-color:#90c9f0;--card-background-color:#222629;--secondary-background-color:#30363d;--divider-color:#424950;--error-color:#ef9696}
</style><main></main>"""


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_PATH") or shutil.which("chromium"),
            headless=True,
        )
        page = await browser.new_page(viewport={"width": 900, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.route(
            "http://bed-card.test/**",
            lambda route: route.fulfill(body=HTML, content_type="text/html"),
        )
        await page.goto("http://bed-card.test/")
        await page.add_script_tag(content=BUNDLE.read_text(), type="module")
        await page.evaluate("customElements.whenDefined('adjustable-bed-card')")
        await page.evaluate(PLACE, json.loads(PLACEMENTS.read_text()))
        await page.evaluate(BOOT)
        card = page.locator("adjustable-bed-card")
        await card.locator(".compact-card").wait_for()
        # Optional header actions must not change title geometry or push tabs.
        measure_header = """selector => {
          const root=card.shadowRoot, header=root.querySelector(selector);
          const box=header.getBoundingClientRect(), title=header.querySelector('.title').getBoundingClientRect();
          return {height:box.height,titleX:title.x,titleY:title.y,titleWidth:title.width,
            tabsY:root.querySelector('.pane-tabs').getBoundingClientRect().y};
        }"""
        for width in [240, 400]:
            await page.locator("main").evaluate("(el,w)=>el.style.width=w+'px'", width)
            await page.evaluate("configure({layout:'full',default_target:'both'})")
            baseline = await page.evaluate(measure_header, ".header")
            for side in ["Left", "Right", "Both"]:
                await card.locator(".pane-tab").filter(has_text=side).click()
                actual = await page.evaluate(measure_header, ".header")
                assert actual == baseline, (width, side, baseline, actual)
            await page.evaluate("configure({navigation_path:undefined})")
            baseline = await page.evaluate(measure_header, ".compact-header")
            await page.evaluate("configure()")
            assert await page.evaluate(measure_header, ".compact-header") == baseline
        await page.locator("main").evaluate("el=>el.style.width='320px'")
        assert await card.locator(".dual-bed-side").count() == 2
        # Readouts name each side by its own part of the device name.
        assert await card.locator(".compact-side-label").all_inner_texts() == ["Left", "Right"]
        await card.get_by_role("button", name="Bed Left", exact=True).click()
        assert await card.locator(".dual-bed-side").count() == 2
        await card.locator(".compact-actions .tile").first.click()
        assert (await page.evaluate("calls.at(-1).entity_id")) == "button.left_preset_flat"
        assert await page.evaluate("location.pathname") == "/"
        await card.get_by_role("button", name="Bed Right", exact=True).click()
        await card.get_by_role("button", name="Stop", exact=True).click()
        assert await page.evaluate("calls.some(c=>c.entity_id==='button.left_stop')")
        assert await page.evaluate("calls.some(c=>c.entity_id==='button.right_stop')")

        # Failed STOP calls remain retryable after switching away from the side.
        # Successful targets clear independently, including per-cover fallbacks.
        for use_covers in [False, True]:
            failed_target = "cover.left_back" if use_covers else "button.left_stop"
            await page.evaluate(
                """async ({useCovers, failedTarget}) => {
              window.stopTestHass=hass;window.failedTarget=failedTarget;
              const entities={...hass.entities};
              if(useCovers){delete entities['button.left_stop'];delete entities['button.right_stop'];}
              let fail=true;
              hass={...hass,entities,callService:(domain,service,data)=>{
                calls.push({domain,service,...data});
                if(data.entity_id===failedTarget && fail){fail=false;return Promise.reject(new Error('BLE unavailable'));}
                return Promise.resolve();
              }};
              card.hass=hass;await configure();calls=[];
            }""",
                {"useCovers": use_covers, "failedTarget": failed_target},
            )
            await card.get_by_role("button", name="Bed Left", exact=True).click()
            await card.locator(".compact-actions .tile").first.click()
            await card.get_by_role("button", name="Bed Right", exact=True).click()
            await card.locator(".compact-stop").click()
            await page.evaluate("card.updateComplete")
            await card.get_by_role("button", name="Both sides", exact=True).click()
            await page.evaluate("calls=[]")
            await card.locator(".compact-stop").click()
            await page.evaluate("card.updateComplete")
            assert await page.evaluate("calls.map(c=>c.entity_id)") == [
                failed_target,
                "button.pair_stop",
            ]
            await page.evaluate("calls=[]")
            await card.locator(".compact-stop").click()
            await page.evaluate("card.updateComplete")
            assert await page.evaluate("calls.map(c=>c.entity_id)") == ["button.pair_stop"]
            await page.evaluate("hass=stopTestHass;card.hass=hass")

        # A late successful STOP cannot discard a newer movement on the same side.
        await page.evaluate("""async () => {
          window.stopTestHass=hass;
          hass={...hass,callService:(domain,service,data)=>{
            calls.push({domain,service,...data});
            if(data.entity_id==='button.left_stop') return new Promise(resolve=>{window.finishStop=resolve});
            return Promise.resolve();
          }};card.hass=hass;await configure();
        }""")
        await card.get_by_role("button", name="Bed Left", exact=True).click()
        await card.locator(".compact-actions .tile").first.click()
        await card.locator(".compact-stop").click()
        await card.locator(".compact-actions .tile").first.click()
        await page.evaluate("async ()=>{finishStop();await card.updateComplete;}")
        await card.get_by_role("button", name="Bed Right", exact=True).click()
        await page.evaluate("calls=[]")
        await card.locator(".compact-stop").click()
        assert await page.evaluate("calls.some(c=>c.entity_id==='button.left_stop')")
        await page.evaluate(
            "async ()=>{finishStop();await card.updateComplete;hass=stopTestHass;card.hass=hass;}"
        )

        # A preset-only target without an exposed STOP cannot start movement.
        await page.evaluate("""async () => {
          window.originalHass=hass;
          const entities={...hass.entities};delete entities['button.pair_stop'];
          hass={...hass,entities};card.hass=hass;await configure({default_target:'both'});
        }""")
        assert await card.locator(".compact-actions .tile").first.is_disabled()
        await page.evaluate("hass=originalHass;card.hass=hass")

        # A target change releases a pointer/keyboard hold on its original side.
        await page.evaluate("configure({show_motors:true})")
        await card.get_by_role("button", name="Bed Left", exact=True).click()
        up = card.get_by_role("button", name="Back up", exact=True).first
        await up.focus()
        await page.keyboard.down("Space")
        await card.get_by_role("button", name="Bed Right", exact=True).click()
        await page.keyboard.up("Space")
        assert await page.evaluate(
            "calls.some(c=>c.entity_id==='cover.left_back' && c.service==='stop_cover')"
        )
        await page.evaluate(
            "async ()=>{await Promise.resolve();await card.updateComplete;calls=[]}"
        )
        await card.locator(".compact-stop").click()
        release_calls = await page.evaluate("calls.map(c=>c.entity_id)")
        assert release_calls == ["button.right_stop"], release_calls

        # Moving keyboard focus to a side tab releases the captured hold.
        # A subsequent side STOP and stale keyup must not stop that cover again.
        await page.evaluate(
            "async ()=>{calls=[];await configure({layout:'full',default_target:'right',show_motors:true})}"
        )
        await card.get_by_role("tab", name="Bed Right", exact=True).click()
        right_up = card.get_by_role("button", name="Back up", exact=True).first
        await right_up.focus()
        await page.keyboard.down("Space")
        await card.get_by_role("tab", name="Bed Left", exact=True).click()
        await card.locator(".stop-all").click()
        assert await page.evaluate(
            "calls.some(c=>c.entity_id==='button.left_stop') && calls.filter(c=>c.entity_id==='cover.right_back' && c.service==='stop_cover').length===1"
        )
        await page.keyboard.up("Space")
        assert (
            await page.evaluate(
                "calls.filter(c=>c.entity_id==='cover.right_back' && c.service==='stop_cover').length"
            )
            == 1
        )

        # Leaving a Both control releases its captured parent STOP immediately,
        # even with a pending pulse. Its later completion must not resume it.
        await page.evaluate("""async ()=>{
          calls=[];
          hass={...hass,callService:(domain,service,data)=>{
            calls.push({domain,service,...data});
            if(data.entity_id==='button.pair_back_up')
              return new Promise(resolve=>{window.finishPairPulse=resolve});
            return Promise.resolve();
          }};
          card.hass=hass;
          await configure({layout:'full',default_target:'both',show_motors:true});
        }""")
        await card.get_by_role("tab", name="Both sides", exact=True).click()
        pair_up = card.get_by_role("button", name="Back up", exact=True).first
        await pair_up.focus()
        await page.keyboard.down("Space")
        assert await page.evaluate("calls.some(c=>c.entity_id==='button.pair_back_up')")
        await card.get_by_role("tab", name="Bed Left", exact=True).click()
        await card.locator(".stop-all").click()
        assert await page.evaluate(
            "calls.map(c=>c.entity_id).filter(id=>id.endsWith('_stop'))"
        ) == ["button.pair_stop", "button.left_stop"]
        await page.keyboard.up("Space")
        await page.evaluate("async ()=>{finishPairPulse();await new Promise(r=>setTimeout(r,0))}")
        assert await page.evaluate(
            "calls.map(c=>c.entity_id).filter(id=>id.endsWith('_stop'))"
        ) == ["button.pair_stop", "button.left_stop"]
        await page.evaluate(
            "async ()=>{hass=stopTestHass;card.hass=hass;await configure({default_target:'right',show_motors:true})} "
        )

        # Side-scoped assistive activation also remains stoppable after a tab change.
        await page.evaluate("calls=[]")
        await card.get_by_role("button", name="Back up", exact=True).first.evaluate("el=>el.click()")
        await card.get_by_role("button", name="Bed Left", exact=True).click()
        await card.locator(".compact-stop").click()
        assert await page.evaluate("calls.some(c=>c.entity_id==='button.right_stop')")

        # Explicitly invalid fixed target cannot silently act on a different side.
        await page.evaluate("configure({default_target:'removed',show_side_selector:false})")
        assert await card.locator(".compact-actions .tile").count() == 0
        assert "Choose an available" in await card.locator(".compact-card").inner_text()

        await page.evaluate(
            "configure({compact_actions:[],show_header:false,compact_labels:'none'})"
        )
        assert await card.locator(".compact-tabs").count() == 0
        assert await card.locator(".compact-actions").count() == 0
        assert await card.locator(".compact-header").count() == 0
        assert await card.locator(".dual-bed-side").count() == 2
        await card.locator(".compact-graphic").click()
        assert await page.evaluate("location.pathname") == "/dashboard/bed"

        # Unknown feedback is not rendered as flat; reduced motion is respected.
        await page.evaluate(
            """hass={...hass,states:{...hass.states,'number.left_back_position':{...hass.states['number.left_back_position'],state:'unknown'}}};card.hass=hass;"""
        )
        await card.locator(".compact-no-position").wait_for()
        assert await card.locator(".dual-bed-side").count() == 0
        await page.evaluate(
            """hass={...hass,states:{...hass.states,'number.left_back_position':{...hass.states['number.left_back_position'],state:'75'}}};card.hass=hass;"""
        )
        await card.locator(".dual-bed-side").first.wait_for()
        await page.emulate_media(reduced_motion="reduce")
        assert (
            await card.locator(".dual-bed-panel").first.evaluate(
                "el=>getComputedStyle(el).transitionDuration"
            )
            == "0s"
        )

        # Every recipe is available in the editor and applies explicit settings.
        await page.evaluate("""window.editor=document.createElement('adjustable-bed-card-editor');
          editor.hass=hass; editor.setConfig(base); document.body.append(editor);
          window.edited=base;editor.addEventListener('config-changed',e=>{edited=e.detail.config;editor.setConfig(edited);card.setConfig(edited)});""")
        editor = page.locator("adjustable-bed-card-editor")
        await editor.get_by_role("button", name="Glance only", exact=True).click()
        assert await page.evaluate("edited.compact_actions.length") == 0
        await editor.get_by_role("button", name="Quick actions", exact=True).click()
        assert await page.evaluate("edited.show_motors") is False
        assert await card.locator(".compact-actions .tile").count() == 3
        await editor.get_by_role("button", name="Compact controls", exact=True).click()
        assert await page.evaluate("edited.show_motors") is True
        assert await card.locator(".compact-motors").count() == 1
        # Dialog settings use the full editor in a separate view, preserving
        # compact settings and explicit full-card defaults across re-opening.
        await page.evaluate("""editor.setConfig({...base,open_dialog:true,show_memory:false,
          memory_save:false,show_graphic_labels:false,dialog_config:{show_memory:false}})""")
        await editor.get_by_role("button", name="Configure dialog full card", exact=True).click()
        assert await editor.get_by_role("button", name="Back to compact configuration").count() == 1
        assert await editor.get_by_text("Compact appearance", exact=True).count() == 0
        assert await editor.get_by_text("Full view path (optional)", exact=True).count() == 0
        assert await editor.get_by_text("Sections", exact=True).count() == 1
        await (
            editor.locator(".row")
            .filter(has_text="Memory")
            .locator("ha-switch")
            .evaluate("el=>{el.checked=true;el.dispatchEvent(new Event('change'))}")
        )
        await (
            editor.locator(".row")
            .filter(has_text="Allow saving positions")
            .locator("ha-switch")
            .evaluate("el=>{el.checked=true;el.dispatchEvent(new Event('change'))}")
        )
        await (
            editor.locator(".row")
            .filter(has_text="Show labels beneath the graphic")
            .locator("ha-switch")
            .evaluate("el=>{el.checked=true;el.dispatchEvent(new Event('change'))}")
        )
        assert await page.evaluate(
            "edited.show_memory === false && edited.memory_save === false && edited.show_graphic_labels === false"
        )
        assert await page.evaluate(
            "edited.dialog_config.show_memory === true && edited.dialog_config.memory_save === true && edited.dialog_config.show_graphic_labels === true"
        )
        await editor.get_by_role("button", name="Back to compact configuration").click()
        assert await editor.get_by_text("Compact appearance", exact=True).count() == 1
        await editor.get_by_role("button", name="Configure dialog full card", exact=True).click()
        assert (
            await editor.locator(".row")
            .filter(has_text="Allow saving positions")
            .locator("ha-switch")
            .evaluate("el=>el.checked")
        )
        await editor.get_by_role("button", name="Back to compact configuration").click()
        await (
            editor.locator(".row")
            .filter(has_text="Open full card in a dialog")
            .locator("ha-switch")
            .evaluate("el=>{el.checked=false;el.dispatchEvent(new Event('change'))}")
        )
        assert (
            await editor.get_by_role(
                "button", name="Configure dialog full card", exact=True
            ).count()
            == 0
        )
        assert await page.evaluate("edited.dialog_config.show_memory") is True
        # Full-card settings include memory available only on a side.
        await page.evaluate("""() => {
          const entity_id='button.left_program_memory_3';
          const sideHass={...hass, entities:{...hass.entities,[entity_id]:{entity_id,device_id:'left',platform:'adjustable_bed',translation_key:'program_memory_3',name:'Memory 3'}},
            formatEntityName:(stateObj)=>sideHass.entities[stateObj.entity_id]?.name||stateObj.entity_id};
          editor.hass=sideHass;editor.setConfig({...base,layout:'full'});
        }""")
        assert "Memory 3" in await editor.locator(".sub").inner_text()
        # A stale target remains repairable after unpairing to a standalone bed.
        await page.evaluate("""async () => {
          editor.hass={...hass, devices:{left:{id:'left',name:'Single bed'}}};
          editor.setConfig({...base,device_id:'left',default_target:'removed'});
          await editor.updateComplete;
        }""")
        stale = editor.locator("label").filter(has_text="Side to control").locator("select")
        await stale.select_option("both")
        assert await page.evaluate("edited.default_target") == "both"
        await editor.evaluate("el=>el.remove()")

        # The same compact renderer supports a one-address pair, including
        # normalized favourites, and standalone beds without a side selector.
        # One device holds every side; keys stay verbatim and bed_side scopes them.
        await page.evaluate("""async () => {window.nativeHass=hass;
          const entities={}, states={};
          for(const [id,entry] of Object.entries(hass.entities)) {
            const side=entry.device_id==='pair'?'both':entry.device_id;
            entities[id]={...entry,device_id:'pair'};
            states[id]={...hass.states[id],attributes:{...hass.states[id].attributes,bed_side:side}};
          }
          hass={...hass,devices:{pair:{id:'pair',name:'Bed'}},entities,states};card.hass=hass;
          await configure({default_target:'right'});}""")
        assert await card.locator(".dual-bed-side").count() == 2
        await card.locator(".compact-actions .tile").first.click()
        assert await page.evaluate("calls.at(-1).entity_id") == "button.right_preset_flat"
        await page.evaluate("""async () => {hass={...nativeHass,devices:{left:{id:'left',name:'Single bed'}}};
          card.hass=hass;await configure({device_id:'left'});}""")
        assert await card.locator(".compact-tabs").count() == 0
        assert await card.locator(".bed-graphic-theme").count() == 1
        # Percentage beds draw a schematic pose without labeling its rotation
        # as measured degrees. Unknown lumbar must not gate the two panels.
        await page.evaluate("""async () => {
          window.degreeHass=hass;
          const states={...hass.states},entities={...hass.entities};
          for(const [key,value] of [['back','50'],['legs','25'],['lumbar','unknown']]) {
            const entity_id='number.left_'+key+'_position';
            entities[entity_id]={entity_id,device_id:'left',platform:'adjustable_bed',translation_key:key+'_position'};
            states[entity_id]={entity_id,state:value,attributes:{unit_of_measurement:'%',friendly_name:key}};
          }
          hass={...hass,states,entities};card.hass=hass;await card.updateComplete;
        }""")
        # All new presentation features are opt-in. Percentage feedback alone
        # must not change the default two-panel degree-only graphic.
        assert await card.locator(".bed-graphic-theme").count() == 0
        assert await card.locator("button.compact-graphic").count() == 1  # existing navigation
        await page.evaluate("configure({device_id:'left',navigation_path:undefined})")
        assert await card.locator("button.compact-graphic").count() == 0
        await page.evaluate(
            "configure({device_id:'left',navigation_path:undefined,open_dialog:false})"
        )
        assert await card.locator("button.compact-graphic").count() == 0
        await page.evaluate("configure({device_id:'left',show_percentage_graphic:true})")
        assert await card.locator(".bed-graphic-label").all_text_contents() == ["50%", "25%"]
        assert await card.locator(".bed-lumbar-panel").count() == 0
        await page.evaluate(
            "configure({device_id:'left',show_percentage_graphic:true,show_lumbar_graphic:true})"
        )
        assert await card.locator(".bed-graphic-label").evaluate_all(LABELS) == [
            "Back 50%",
            "Lumbar ?",
            "Legs 25%",
        ]
        assert (
            await card.locator(".bed-panel[transform]").last.get_attribute("transform")
            == "rotate(37.5 122 70)"
        )
        assert "is-unknown" in await card.locator(".bed-lumbar-panel").get_attribute("class")
        await page.evaluate("""async () => {
          hass={...hass,states:{...hass.states,'number.left_lumbar_position':{...hass.states['number.left_lumbar_position'],state:'100'}}};
          card.hass=hass;await card.updateComplete;
        }""")
        assert "is-measured" in await card.locator(".bed-lumbar-panel").get_attribute("class")
        assert (await card.locator(".bed-graphic-label").evaluate_all(LABELS))[1] == "Lumbar 100%"
        # Hide only the SVG labels, preserving panels, readouts and full details.
        readout = await card.locator(".compact-position").inner_text()
        await page.evaluate(
            "configure({device_id:'left',show_percentage_graphic:true,show_lumbar_graphic:true,show_graphic_labels:false,open_dialog:true})"
        )
        assert await card.locator(".bed-graphic-label").count() == 0
        assert await card.locator(".bed-lumbar-panel").count() == 1
        assert await card.locator(".compact-position").inner_text() == readout
        assert await card.locator(".compact-actions .tile").count() > 0
        await card.locator(".compact-graphic").click()
        assert await card.locator("dialog .bed-graphic-label").count() == 0
        assert await card.locator("dialog .bed-lumbar-panel").count() == 1
        await card.locator("dialog").get_by_role("button", name="Close", exact=True).click()
        await card.locator("dialog").wait_for(state="detached")
        await page.evaluate(
            "configure({device_id:'left',layout:'full',show_percentage_graphic:true,show_lumbar_graphic:true})"
        )
        assert await card.locator(".bed-graphic-label").evaluate_all(LABELS) == [
            "Back 50%",
            "Lumbar 100%",
            "Legs 25%",
        ]
        await page.evaluate("""async () => {
          hass={...hass,states:{...hass.states,'number.left_back_position':{...hass.states['number.left_back_position'],state:'unknown'}}};
          card.hass=hass;await configure({device_id:'left',show_percentage_graphic:true,show_lumbar_graphic:true});
        }""")
        assert await card.locator(".bed-graphic-theme").count() == 0
        assert await card.locator(".compact-no-position").count() == 1
        await page.evaluate("hass=degreeHass;card.hass=hass;")
        # Full details stay in a modal and opening/closing is read-only.
        await page.evaluate("configure({device_id:'left',open_dialog:true})")
        call_count = await page.evaluate("calls.length")
        original_url = page.url
        await card.locator(".compact-graphic").click()
        dialog = card.locator("dialog")
        assert await dialog.is_visible()
        assert await dialog.locator(".section-heading").count() > 0
        assert page.url == original_url
        assert await page.evaluate("calls.length") == call_count
        await page.evaluate("""async () => {
          hass={...hass,states:{...hass.states,'number.left_back_position':{...hass.states['number.left_back_position'],state:'42'}}};
          card.hass=hass;await card.updateComplete;
          await card.shadowRoot.querySelector('dialog adjustable-bed-card').updateComplete;
        }""")
        assert "Back 42°" in await dialog.locator(".bed-graphic-label").all_text_contents()
        await dialog.get_by_role("button", name="Close", exact=True).click()
        await card.locator("dialog").wait_for(state="detached")
        await card.locator(".compact-graphic").click()
        await page.keyboard.press("Escape")
        await card.locator("dialog").wait_for(state="detached")
        assert await page.evaluate("calls.length") == call_count
        # Dialog overrides can hide sections without changing the underlying
        # compact card or navigating to another device.
        await page.evaluate(
            "configure({device_id:'left',open_dialog:true,dialog_config:{show_graphic:false,show_memory:false}})"
        )
        await card.locator(".compact-graphic").click()
        assert await card.locator("dialog .bed-graphic").count() == 0
        assert await card.locator("dialog .section-heading").filter(has_text="Memory").count() == 0
        await card.locator("dialog").get_by_role("button", name="Close", exact=True).click()
        await card.locator("dialog").wait_for(state="detached")
        # Abandoning the dialog mid-hold still sends STOP to the held bed.
        await page.evaluate("configure({device_id:'left',open_dialog:true})")
        await card.locator(".compact-graphic").click()
        await card.locator("dialog").get_by_role("button", name="Back up", exact=True).first.focus()
        await page.keyboard.down("Space")
        await page.wait_for_function(
            "calls.some(c=>c.entity_id==='cover.left_back' && c.service==='open_cover')"
        )
        await page.keyboard.press("Escape")
        await page.keyboard.up("Space")
        await card.locator("dialog").wait_for(state="detached")
        assert await page.evaluate(
            "calls.some(c=>c.entity_id==='cover.left_back' && c.service==='stop_cover')"
        )
        # Inside the dialog, a hold renews its lease and tap to move toggles a
        # motor. Closing the dialog mid-move sends STOP and ends the renewals.
        await page.evaluate("""async () => {
          const states={...hass.states};
          for (const motor of ['back','legs']) {
            const id='cover.left_'+motor;
            states[id]={...states[id],attributes:{...states[id].attributes,hold_lease_mode:'stream',hold_lease_motor:motor}};
          }
          // The backend keeps a leased movement call open while the hold lasts.
          hass={...hass,states,callService:(domain,service,data)=>{
            calls.push({domain,service,...data});
            return service==='timed_move'?new Promise(()=>{}):Promise.resolve();
          }};card.hass=hass;calls=[];
          await configure({device_id:'left',open_dialog:true});
        }""")
        leases = (
            "calls.filter(c=>c.service==='timed_move' && c.motor==='back' && c.direction==='up')"
        )
        stopped = """cancelled => {
          const lease = calls.find(c => c.service === 'timed_move');
          return calls.some(c => c.domain === 'adjustable_bed' && c.service === 'stop_all'
            && c.device_id === 'left' && c.side === 'left'
            && c.hold_owner && c.hold_generation
            && c.hold_owner === lease.hold_owner && c.hold_generation === lease.hold_generation
            && Boolean(c.hold_cancelled) === cancelled);
        }"""
        await card.locator(".compact-graphic").click()
        await card.locator("dialog").get_by_role("button", name="Back up", exact=True).first.focus()
        await page.keyboard.down("Space")
        await page.wait_for_function(f"{leases}.length >= 3")
        await page.keyboard.up("Space")
        await page.wait_for_function(stopped, arg=False)
        assert await page.evaluate(f"new Set({leases}.map(c=>c.hold_owner)).size") == 1
        await card.locator("dialog").get_by_role("button", name="Close", exact=True).click()
        await card.locator("dialog").wait_for(state="detached")
        await page.evaluate(
            "async () => {calls=[];await configure({device_id:'left',open_dialog:true,tap_to_move:true})}"
        )
        await card.locator(".compact-graphic").click()
        tap_up = card.locator("dialog").get_by_role("button", name="Back up", exact=True).first
        await tap_up.click()
        await page.wait_for_function(f"{leases}.length >= 3")
        assert await tap_up.get_attribute("aria-pressed") == "true"
        await page.keyboard.press("Escape")
        await card.locator("dialog").wait_for(state="detached")
        await page.wait_for_function(stopped, arg=True)
        renewals = await page.evaluate(f"{leases}.length")
        await page.wait_for_timeout(600)
        assert await page.evaluate(f"{leases}.length") == renewals
        # A screen reader click on a latched pressure button has no key-up.
        # It needs a finite hold of its own, independent of the previous lease.
        await page.evaluate("""async () => {
          const id='button.left_firm';
          hass={...hass,entities:{...hass.entities,[id]:{entity_id:id,device_id:'left',
            platform:'adjustable_bed',name:'Increase pressure'}},
            states:{...hass.states,[id]:{entity_id:id,state:'unknown',last_changed:'',last_updated:'',
              attributes:{card_section:'utility',held_control:'firm',hold_start_delay_ms:500,
                hold_release_delay_ms:0,hold_lease_mode:'latched',press_latches:true}}}};
          calls=[];card.hass=hass;
          await configure({device_id:'left',layout:'full',default_target:'left'});
        }""")
        await card.get_by_role("button", name="Increase pressure", exact=True).evaluate("el=>el.click()")
        assert await page.evaluate("calls") == [{
            "domain": "adjustable_bed", "service": "hold_control", "device_id": ["left"],
            "control": "firm", "duration": 0.75,
        }]
        # The percentage graphic draws each estimate state in its own style:
        # dashed, grey and dashed with its last estimate, or faint dotted flat.
        for state, labels, dash, fill in [
            ("tracking", ["Back ≈ 40%", "Legs ≈ 20%"], "5px, 4px", "0.45"),
            ("unconfirmed", ["Back Was ≈ 40%", "Legs Was ≈ 20%"], "5px, 4px", "0.3"),
            ("unknown", ["Back ?", "Legs ?"], "1px, 3px", "0.08"),
        ]:
            await page.evaluate(
                """async (state) => {
              const states={...hass.states},entities={...hass.entities};
              for (const [key,value] of [['back','40'],['legs','20']]) {
                delete entities['number.left_'+key+'_position'];
                const entity_id='number.left_'+key+'_position_estimated';
                entities[entity_id]={entity_id,device_id:'left',platform:'adjustable_bed',translation_key:key+'_position_estimated'};
                states[entity_id]={entity_id,state:value,attributes:{estimate_state:state,last_estimate:Number(value)}};
              }
              hass={...hass,states,entities};card.hass=hass;
              await configure({device_id:'left',layout:'full',show_percentage_graphic:true});
            }""",
                state,
            )
            assert await card.locator(".bed-graphic-label").evaluate_all(LABELS) == labels
            surfaces = await card.locator(".bed-graphic .bed-panel").evaluate_all(SURFACES)
            style = "estimated" if state == "tracking" else state
            assert all(
                f"is-{style}" in cls and d == dash and f == fill for cls, d, f in surfaces
            ), surfaces
        await page.evaluate(
            "async () => {hass=nativeHass;card.hass=hass;await configure({show_motors:true})}"
        )
        # A position row's name carries its value, and a held tile, like the
        # motor arrows, keeps the page from scrolling under a drifting finger.
        await page.evaluate("""async () => {
          const id='button.left_massage_head_up',back='number.left_back_position';
          hass={...hass,entities:{...hass.entities,[id]:{entity_id:id,device_id:'left',
            platform:'adjustable_bed',translation_key:'massage_head_up',name:'Head massage up'},
            [back]:{entity_id:back,device_id:'left',platform:'adjustable_bed',translation_key:'back_position'}},
            states:{...hass.states,[id]:{entity_id:id,state:'unknown',last_changed:'',last_updated:'',
              attributes:{bed_side:'left',held_control:'massage_head_up',hold_start_delay_ms:0,
                hold_release_delay_ms:0}},
              [back]:{entity_id:back,state:'38',last_changed:'',last_updated:'',
                attributes:{bed_side:'left',unit_of_measurement:'°'}}}};
          card.hass=hass;
          await configure({device_id:'left',default_target:'left',layout:'full',show_motors:true,show_massage:true});
        }""")
        assert await card.locator(".position-label").first.evaluate(
            "el=>el.hasAttribute('aria-label')"
        ) is False
        assert "38" in await card.locator(".position-label").first.inner_text()
        held = card.get_by_role("button", name="Head massage up", exact=True)
        assert await held.evaluate("el=>getComputedStyle(el).touchAction") == "none"
        flat = card.get_by_role("button", name="Flat", exact=True)
        assert await flat.evaluate("el=>getComputedStyle(el).touchAction") == "manipulation"
        # A fan key in the climate section presses, like the massage keys.
        await page.evaluate("""async () => {
          const id='button.left_head_fan';
          hass={...nativeHass,entities:{...nativeHass.entities,[id]:{entity_id:id,device_id:'left',
            platform:'adjustable_bed',translation_key:'catalog_climate',name:'Head fan'}},
            states:{...nativeHass.states,[id]:{entity_id:id,state:'unknown',last_changed:'',last_updated:'',
              attributes:{bed_side:'left',card_section:'climate'}}}};
          card.hass=hass;calls=[];
          await configure({device_id:'left',default_target:'left',layout:'full',show_climate:true});
        }""")
        await card.get_by_role("button", name="Head fan", exact=True).click()
        assert await page.evaluate("calls.map(c=>c.service+' '+c.entity_id)") == [
            "press button.left_head_fan"
        ]
        await page.evaluate(
            "async () => {hass=nativeHass;card.hass=hass;await configure({show_motors:true})}"
        )

        for width in [180, 240, 320, 440]:
            await page.locator("main").evaluate("(el,width)=>el.style.width=width+'px'", width)
            assert await card.locator("ha-card").evaluate("el=>el.scrollWidth<=el.clientWidth+1"), (
                width
            )
        if output := os.environ.get("CARD_SCREENSHOT_DIR"):
            root = Path(output)
            root.mkdir(parents=True, exist_ok=True)
            await page.locator("main").evaluate("el=>el.style.width='320px'")
            await page.evaluate("hass.states['number.left_back_position'].state='38'")
            for preset, config in [
                ("a", {"compact_actions": [], "compact_labels": "names"}),
                ("b", {}),
                ("c", {"show_motors": True}),
            ]:
                await page.evaluate("configure", config)
                await card.screenshot(path=str(root / f"compact-{preset}.png"))
        assert not errors, errors
        await browser.close()
        print(
            "Compact browser checks passed: routing, hold cleanup, STOP ownership, editor recipes, navigation, feedback, motion, responsive sizing."
        )


asyncio.run(main())
