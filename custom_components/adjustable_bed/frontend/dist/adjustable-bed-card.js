/* adjustable-bed-card 5.2.1 — ships with the Adjustable Bed integration. Do not edit; build from frontend/src. */
var Oi=Object.defineProperty;var ji=Object.getOwnPropertyDescriptor;var A=(n,s,e,t)=>{for(var i=t>1?void 0:t?ji(s,e):s,o=n.length-1,r;o>=0;o--)(r=n[o])&&(i=(t?r(s,e,i):r(i))||i);return t&&i&&Oi(s,e,i),i};function Ne(n,s,e=n?.entities[s]?.device_id){let t=n?.states[s]?.attributes,i=t?.hold_lease_mode;if(i!=="stream"&&i!=="latched"||!e)return;let o=t?.hold_lease_motor,r=t?.bed_side;return{deviceId:e,...typeof o=="string"&&o?{motor:o}:{},...r==="left"||r==="right"||r==="both"?{side:r}:{}}}function O(n,s){return n.holdLease?n.heldControls?.[s]??n.heldControl?!!n.deviceId:!!(n.timedMove??n.holdLease.motor):!1}function zi(n,s){return!!(n.heldControls?.[s]??n.heldControl)||O(n,s)}var Ni=3e4;function jt(n,s){return!(n.heldControls?.[s]??n.heldControl)||O(n,s)}function zt(n,s,e,t){if(s.heldControls?.[e]??s.heldControl)return Ft(n,s,e,t);if(!O(s,e)||!s.holdLease)return;let i=s.timedMove??{deviceId:s.holdLease.deviceId,motor:s.holdLease.motor,side:s.holdLease.side};return n?.callService("adjustable_bed","timed_move",{device_id:i.deviceId,...i.side?{side:i.side}:{},motor:i.motor,direction:e,duration_ms:750,hold_owner:t.owner,hold_generation:t.generation})}function Nt(n,s,e,t,i=!1){let o=s.heldControls?.[e]??s.heldControl,r=s.timedMove??s.holdLease,a=o?s.deviceId:r?.deviceId,l=o?s.holdLease?.side:r?.side;if(a)return n?.callService("adjustable_bed","stop_all",{device_id:a,...l==="left"||l==="right"||l==="both"?{side:l}:{},hold_owner:t.owner,hold_generation:t.generation,...i?{hold_cancelled:!0}:{}})}function Fe(n,s){let e=n?.entities[s],t=n?.states[s]?.attributes,i=t?.hold_release_button_key;if(!(!e?.device_id||typeof i!="string"))return Object.values(n?.entities??{}).find(o=>{let r=n?.states[o.entity_id],a=r?.attributes.bed_side;return o.device_id===e.device_id&&o.entity_id.startsWith("button.")&&o.translation_key===i&&r!==void 0&&r.state!=="unavailable"&&(!a||!t?.bed_side||a===t.bed_side)})?.entity_id}function Ge(n,s){let e=n?.entities[s]?.device_id,t=n?.states[s]?.attributes;if(t?.requires_confirmation===!0)return;let i=t?.held_control,o=t?.hold_start_delay_ms,r=t?.hold_release_delay_ms;if(!e||typeof i!="string"||typeof o!="number"||!Number.isFinite(o)||o<0||typeof r!="number"||!Number.isFinite(r)||r<0)return;let a=Fe(n,s),l=Ne(n,s,e);if(!(typeof t?.hold_release_button_key=="string"&&!a&&!l))return{...a?{releaseButton:a}:{},...l?{holdLease:l}:{},key:s,up:s,deviceId:e,holdEntityId:s,heldControl:{control:i,startDelayMs:o,releaseDelayMs:r,...t?.tap_before_hold===!0?{tapBeforeHold:!0}:{},...t?.press_latches===!0?{pressLatches:!0}:{}}}}function ot(n,s,e){if(s.timedMove)return n?.callService("adjustable_bed","timed_move",{device_id:s.timedMove.deviceId,...s.timedMove.side?{side:s.timedMove.side}:{},motor:s.timedMove.motor,direction:e,duration_ms:1e3});if(s.cover)return n?.callService("cover",e==="up"?"open_cover":"close_cover",{entity_id:s.cover});let t=e==="up"?s.up:s.down;return t?n?.callService("button","press",{entity_id:t}):void 0}function Ft(n,s,e,t){let i=s.heldControls?.[e]??s.heldControl;if(!i||!s.deviceId)return;let o=s.holdLease?.side??n?.states[s.holdEntityId??s.cover??""]?.attributes.bed_side,r={device_id:[s.deviceId],control:i.control,duration:750/1e3,...t?{hold_owner:t.owner,hold_generation:t.generation}:{}};return(o==="left"||o==="right"||o==="both")&&(r.side=o),n?.callService("adjustable_bed","hold_control",r)}function Gt(n,s,e){((s.heldControls?.[e]??s.heldControl)?.pressLatches?Ft:ot)(n,s,e)?.catch(()=>{})}function Kt(n,s,e,t){let i=()=>t(),o=()=>{e()&&t()};n.addEventListener("blur",i),s.addEventListener("visibilitychange",o);let r=!0;return()=>{r&&(r=!1,n.removeEventListener("blur",i),s.removeEventListener("visibilitychange",o))}}function Ut(n,s){let e=s[n]?.parent_device_id??s[n]?.via_device_id;return e&&s[e]?e:void 0}function Fi(n,s){return Object.values(s).some(e=>(e.parent_device_id??e.via_device_id)===n)}function je(n,s){let e=n.states[s]?.attributes,t=e?.bed_side??e?.side,i=t==="left"||t==="right"||t==="both"?t:void 0,o=n.entities[s]?.translation_key==="stop_both"?"both":void 0;if(!(i&&o&&i!==o))return i??o}function Ot(n,s){let e=n.entities[s];return e?.platform==="adjustable_bed"&&s.startsWith("button.")&&(e.translation_key==="stop"||e.translation_key==="stop_both")}function F(n,s){if(!n||!s)return;let e=n.entities[s]?.device_id;if(!e)return;let t=n.devices??{},i=Ut(e,t),o=je(n,s)??(!i&&Fi(e,t)?"both":void 0);return{deviceId:i&&o?i:e,side:o,physicalDeviceId:e,...i?{parentDeviceId:i}:{},...o==="both"?{physicalChildIds:Object.entries(t).filter(([,r])=>(r.parent_device_id??r.via_device_id)===e).map(([r])=>r)}:{}}}function ve(n,s){return(n.parentDeviceId??n.deviceId)!==(s.parentDeviceId??s.deviceId)?!1:n.side==="both"||s.side==="both"?!0:n.side&&s.side?n.side===s.side:!n.physicalDeviceId||!s.physicalDeviceId||n.physicalDeviceId===s.physicalDeviceId}function nt(n,s){if(!n||!s)return[];let e=n.entities[s]?.device_id;if(!e)return[];let t=je(n,s);if(t==="left"||t==="right"){let d=t==="left"?"right":"left",h=Object.values(n.entities).filter(g=>g.entity_id!==s&&g.device_id===e&&Ot(n,g.entity_id)&&je(n,g.entity_id)===d);if(h.length===1)return[h[0].entity_id]}let i=n.devices??{},o=Ut(e,i);if(!o)return[];let r=Object.entries(i).filter(([,d])=>(d.parent_device_id??d.via_device_id)===o).map(([d])=>d);if(r.length!==2||!r.includes(e))return[];let a=r.find(d=>d!==e),l=Object.values(n.entities).filter(d=>{if(d.device_id!==a||!Ot(n,d.entity_id))return!1;let h=je(n,d.entity_id);return h!=="both"&&(h===void 0||h!==t)});return l.length===1?[l[0].entity_id]:[]}function Oe(n){let s=n.holdEntityId??n.cover??n.up??n.down??"";return`${n.key}\0${s}`}var ze=class{constructor(s,e={setTimeout:(t,i)=>globalThis.setTimeout(t,i),clearTimeout:t=>globalThis.clearTimeout(t)}){this.actions=s;this.timers=e;this._key=null;this._motor=null;this._scopeStops=[];this._remainingStops=[];this._stopTargetGenerations=new Map;this._keyboardKey=null;this._motorId=null;this._cover=null;this._stop=null;this._pointerId=null;this._generation=0;this._repeatBlocked=!1;this._tapDirection=null;this._leaseOwner=`card-${Math.random().toString(36).slice(2,12)}`;this._started=!1;this._releaseId=0;this._pendingReleases=new Map}get heldKey(){return this._key}start(s,e,t,i,o=i?[i]:[],r=[],a=null,l){if(this._key!==null)return;let d=Array.isArray(o)?o:[];this._target=Array.isArray(o)?l:o,this._flushPendingForTarget(i??s.cover??s.key),this._key=s.key,this._motor=Object.freeze({...s,...s.timedMove?{timedMove:Object.freeze({...s.timedMove})}:{}}),this._motorId=Oe(s),this._cover=s.cover??null,this._stop=i??null,this._scopeStops=[...new Set([...d,...i?[i]:[],...s.cover?[s.cover]:[],...this._targetScope(this._target)])],this._remainingStops=[...new Set(r)],this.claimStopScope(this._scopeStops),this._pointerId=t,this._keyboardKey=a;let h=++this._generation;this._heldControl=s.heldControls?.[e]??s.heldControl,this._releaseButton=s.releaseButton;let g=this.actions.lease!==void 0&&zi(s,e);if(this._heldControl){let u=this._heldControl.startDelayMs;u<=0?this._startHeldControl(this._motor,e,h,g):this._startTimer=this.timers.setTimeout(()=>this._startHeldControl(this._motor??s,e,h,g),u);return}this._started=!0,g?this._leaseHold(this._motor,e,h):this._repeat(this._motor,e,h)}get tapMoving(){return this._tapDirection!==null}tapDirection(s){return this._tapDirection!==null&&this._motorId===Oe(s)?this._tapDirection:void 0}tap(s,e,t,i=t?[t]:[],o=[],r){if(this._tapDirection!==null){this.endTap();return}if(this._key!==null||(s.heldControls?.[e]??s.heldControl)&&!(this.actions.lease&&O(s,e))||(this._tapDirection=e,this.start(s,e,null,t,i,o,null,r),this._tapDirection===null))return;let l=this._generation;this._tapTimer=this.timers.setTimeout(()=>{l===this._generation&&this.endTap()},Ni),this.actions.changed?.()}endTap(){this._tapDirection!==null&&this._motor&&this.end(this._motor)}retireTap(){this._tapDirection!==null&&this._reset()}_targetScope(s){if(!s)return[];let e=s.side==="left"||s.side==="right"?[s.side]:["left","right"];return[...new Set([s.deviceId,...s.physicalDeviceId?[s.physicalDeviceId]:[],...s.physicalChildIds??[]])].flatMap(i=>e.map(o=>`target:${i}:${o}`))}claimStopScope(s,e){for(let t of new Set([...s,...this._targetScope(e)]))this._stopTargetGenerations.set(t,(this._stopTargetGenerations.get(t)??0)+1)}_startHeldControl(s,e,t,i){this._startTimer=void 0,!(t!==this._generation||this._motorId!==Oe(s))&&(this._started=!0,i&&this._leaseHold(s,e,t))}_leaseHold(s,e,t){let i={owner:this._leaseOwner,generation:t},o=O(s,e),r=(s.heldControls?.[e]??s.heldControl)?.scopedRelease===!0;this._leasedRelease=o||r?{motor:s,direction:e,call:i}:void 0;let a=!0,l=()=>{a=!1,t===this._generation&&(this._renewTimer!==void 0&&(this.timers.clearTimeout(this._renewTimer),this._renewTimer=void 0),this.retireTap())},d=()=>{l(),!o&&t===this._generation&&this._reset()},h=this.actions.lease?.(s,e,i,!0);if(!h||(h.then(d,d),r&&!o))return;let g=()=>{this._renewTimer=void 0,!(!a||t!==this._generation||this._repeatBlocked)&&(this.actions.lease?.(s,e,i)?.catch(l),this._renewTimer=this.timers.setTimeout(g,250))};this._renewTimer=this.timers.setTimeout(g,250)}async _repeat(s,e,t){let i=this._motor;if(i)try{for(;t===this._generation&&!this._repeatBlocked;){let o=this.actions.pulse(i,e);if(!o)return;this._pulseInFlight=o;try{await o}finally{this._pulseInFlight===o&&(this._pulseInFlight=void 0)}}}catch{}finally{t===this._generation&&this.retireTap()}}_targetKey(s=this._stop??void 0,e=this._cover??void 0){return s??e??this._key??""}_release(s,e=!1){return s.lease&&this.actions.releaseLease?(this.actions.releaseLease(s.lease.motor,s.lease.direction,s.lease.call,e),s.cover??s.stopEntityId??s.releaseButton):s.releaseButton?e?(this.actions.cancelHold?this.actions.cancelHold(s.releaseButton):this.actions.stopBed(s.stopEntityId),s.releaseButton):(this.actions.stopBed(s.releaseButton),s.releaseButton):s.cover?(this.actions.stopCover(s.cover,s.stopEntityId),s.cover):(this.actions.stopBed(s.stopEntityId),s.stopEntityId)}_scheduleRelease(){let s={id:++this._releaseId,lease:this._leasedRelease,releaseButton:this._releaseButton,motorKey:this._key??"",targetKey:this._targetKey(),target:this._target,cover:this._cover??void 0,stopEntityId:this._stop??void 0,scopeGenerations:new Map(this._scopeStops.map(t=>[t,this._stopTargetGenerations.get(t)??0]))};this._pendingReleases.set(s.id,s);let e=this._heldControl?.releaseDelayMs??0;if(e<=0){this._runRelease(s);return}s.timer=this.timers.setTimeout(()=>this._runRelease(s),e)}_runRelease(s,e=!1){if(this._pendingReleases.delete(s.id)&&(s.timer!==void 0&&this.timers.clearTimeout(s.timer),[...s.scopeGenerations].every(([t,i])=>this._stopTargetGenerations.get(t)===i)))return this._release(s,e)}_flushPendingForTarget(s){let e=new Set;for(let t of[...this._pendingReleases.values()]){let i=t.targetKey;i===s&&(this._runRelease(t),e.add(i))}return e}_flushAllReleases(s){let e=new Set;for(let t of[...this._pendingReleases.values()]){let i=t.targetKey;i===s?(this._pendingReleases.delete(t.id),t.timer!==void 0&&this.timers.clearTimeout(t.timer)):(this._runRelease(t),e.add(i))}return e}_targetsOverlap(s,e,t,i){return t!==void 0&&s===t?!0:!!e&&!!i&&ve(e,i)}_discardReleasesOverlapping(s,e){let t=!1;for(let i of[...this._pendingReleases.values()])!i.scopeGenerations.has(s)&&!this._targetsOverlap(i.targetKey,i.target,s,e)||(this._pendingReleases.delete(i.id),i.timer!==void 0&&this.timers.clearTimeout(i.timer),i.target?.side==="both"&&[...i.scopeGenerations].every(([o,r])=>this._stopTargetGenerations.get(o)===r)&&(t=!0));return t}_discardAllReleases(){for(let s of this._pendingReleases.values())s.timer!==void 0&&this.timers.clearTimeout(s.timer);this._pendingReleases.clear()}endFromPointer(s,e,t,i,o=!1){this._pointerId===null||e!==this._pointerId||t&&(i!==void 0&&this._stop!==i||this.end(s,i,o))}endActiveFromPointer(s,e,t=!1){!this._motor||this._pointerId===null||this.endFromPointer(this._motor,s,e,void 0,t)}endKeyboard(s,e,t,i=!1){this._pointerId!==null||this._tapDirection!==null||!this._motor||s&&!this._ownsRelease(s,e)||e!==void 0&&this._stop!==e||t!==void 0&&this._keyboardKey!==null&&this._keyboardKey!==t||this.end(this._motor,e,i)}end(s,e,t=!1){if(!this._ownsRelease(s,e))return;let i=this._started,o=this._heldControl!==void 0,r=!i&&!t&&this._heldControl?.tapBeforeHold?this._motor:null,a={lease:this._leasedRelease,releaseButton:this._releaseButton,cover:this._cover??void 0,stopEntityId:this._stop??void 0};i&&o&&(t&&(a.lease||a.releaseButton)?this._release(a,!0):this._scheduleRelease()),this._reset(),r&&this.actions.pulse(r,"up")?.catch(()=>{}),!(!i||o)&&this._release(a,t)}_ownsRelease(s,e){return this._key!==s.key?!1:e===void 0?this._motorId===Oe(s):this._stop===e}cancel(s,e=!1){if(!s)return!1;let t=this._key===s.key;t&&this._reset();let i=!1;if(e)for(let o of[...this._pendingReleases.values()])o.motorKey===s.key&&(this._pendingReleases.delete(o.id),o.timer!==void 0&&this.timers.clearTimeout(o.timer),i=!0);return t||i}stopCover(s,e,t,i,o=[]){let r=s.cover;if(!r)return;let a=e!==void 0&&e.side!=="both",l=new Set,d=new Map,h,g=f=>{for(let x of f)x!==i&&(l.add(x),d.set(x,this._stopTargetGenerations.get(x)??0))};if(this._key!==null&&(t==="side"||this._key===s.key)&&(r===this._cover||i!==void 0&&this._scopeStops.includes(i)||this._targetsOverlap(this._targetKey(),this._target,r,e))){let f=this._target?.side==="both"&&a||i!==void 0&&this._remainingStops.includes(i);this._started&&f&&(i&&g(this._remainingStops),this._heldControl&&g(o)),h=this._pulseInFlight,f&&!this._heldControl&&l.size===0?this._repeatBlocked=!0:this._reset()}for(let f of[...this._pendingReleases.values()]){let x=f.target?.side==="both"&&f.target.deviceId===e?.deviceId&&(e?.side==="left"||e?.side==="right");t!=="side"&&x||t!=="side"&&f.motorKey!==s.key||!(f.cover===r||i!==void 0&&f.scopeGenerations.has(i)||this._targetsOverlap(f.targetKey,f.target,r,e))||(this._pendingReleases.delete(f.id),f.timer!==void 0&&this.timers.clearTimeout(f.timer),a&&f.target?.side==="both"&&[...f.scopeGenerations].every(([b,$])=>this._stopTargetGenerations.get(b)===$)&&g(o))}let u=this._key!==null?this._stop:null,y=()=>{for(let f of l)f!==u&&(this._stopTargetGenerations.get(f)??0)===d.get(f)&&this.actions.stopBed(f)};h?h.then(y,y):y()}stopAll(s,e,t,i=[]){let o=s??this._stop??void 0,r=this._key!==null&&this._started?{releaseButton:this._releaseButton,cover:this._cover??void 0,stopEntityId:this._stop??void 0}:void 0,a=typeof t=="object"?t:void 0,l=typeof t=="string"?t:void 0,d=[...new Set([...Array.isArray(e)?e:o?[o]:this._scopeStops,...this._targetScope(a),...o?[o]:[]])],h=e===!0&&!a,g=l===void 0||l===this._key||o===this._cover,u=this._key!==null&&g&&(h||d.length===0||this._scopeStops.some($=>d.includes($))||this._targetsOverlap(this._targetKey(),this._target,o,a)),y=!1;s!==void 0&&(h?this._discardAllReleases():y=this._discardReleasesOverlapping(s,a)),y||=u&&this._started&&this._heldControl!==void 0&&this._target?.side==="both";let f=[...new Set([...u&&this._started?this._remainingStops:[],...y?i:[]])].filter($=>!d.includes($)&&$!==this._stop),x=u?this._pulseInFlight:void 0,b=new Map(f.map($=>[$,this._stopTargetGenerations.get($)??0]));if(u&&this._reset(),s===void 0){let $=this._flushAllReleases(),C=r?.stopEntityId??r?.cover;r&&(C===void 0||!$.has(C))?this._release(r):!r&&$.size===0&&this.actions.stopBed(o)}else this.actions.stopBed(s);if(f.length>0){let $=()=>{for(let C of f)(this._stopTargetGenerations.get(C)??0)===b.get(C)&&this.actions.stopBed(C)};x?x.then($,$):$()}}abandon(){let s=this._key===null?null:{lease:this._leasedRelease,releaseButton:this._releaseButton,cover:this._cover??void 0,stopEntityId:this._stop??void 0},e=this._started;this._reset();let t=new Set,i=o=>{o!==void 0&&t.add(o)};s&&e&&i(this._release(s,!0));for(let o of[...this._pendingReleases.values()])i(this._runRelease(o,!0));return[...t]}releaseOnFocusLoss(){this.abandon()}cancelForStopScope(s){let e=!1;for(let t of[...this._pendingReleases.values()])s.includes(t.targetKey)&&(this._pendingReleases.delete(t.id),t.timer!==void 0&&this.timers.clearTimeout(t.timer),e=!0);return this._key!==null&&this._scopeStops.some(t=>s.includes(t))&&(this._reset(),e=!0),e}_reset(){this._startTimer!==void 0&&this.timers.clearTimeout(this._startTimer),this._startTimer=void 0,this._renewTimer!==void 0&&this.timers.clearTimeout(this._renewTimer),this._renewTimer=void 0,this._tapTimer!==void 0&&this.timers.clearTimeout(this._tapTimer),this._tapTimer=void 0;let s=this._tapDirection!==null;this._tapDirection=null,this._key=null,this._motor=null,this._scopeStops=[],this._remainingStops=[],this._keyboardKey=null,this._pulseInFlight=void 0,this._motorId=null,this._cover=null,this._stop=null,this._target=void 0,this._pointerId=null,this._repeatBlocked=!1,this._started=!1,this._heldControl=void 0,this._releaseButton=void 0,this._leasedRelease=void 0,this._generation++,s&&this.actions.changed?.()}};function It(n,s,e){let t=()=>{n.abandon()},i=()=>{s.visibilityState==="hidden"&&t()};return s.addEventListener("visibilitychange",i),e.addEventListener("pagehide",t),()=>{s.removeEventListener("visibilitychange",i),e.removeEventListener("pagehide",t)}}function ie(n,s,e,t,i){n.stopAll(s,e??(s?[s]:void 0),t??F(i,s),nt(i,s))}function G(n,s){let e=s?n?.devices[s]:void 0;return(e?.name_by_user||e?.name)?.trim()||void 0}function S(n,s,e=s){let t=n?.states[s];return(t?n.formatEntityName(t,{type:"entity"}):n?.entities[s]?.name)||e}function Vt(n,s){if(!s||n.length<=s.length||!n.toLowerCase().startsWith(s.toLowerCase()))return n;let e=n.slice(s.length);return/^[\s\-·:,]/.test(e)&&e.replace(/^[\s\-·:,]+/,"")||n}var j="adjustable_bed",K=["graphic","motors","firmness","presets","saved_positions","memory","lighting","massage","audio","utility","climate","connection"],qt=["back","legs","back_legs","head","head_side_a","head_side_b","feet","langjue_foot","lumbar","pillow","langjue_head_tilt","lumbar_upper","lumbar_lower","neck","tilt","hip","bed_height","stand","lift","rotate","stair"],Wt=["preset_flat","preset_zero_g","preset_anti_snore","preset_tv","preset_lounge","preset_reading","preset_swing","preset_incline","preset_both_up","preset_yoga"],Ke=n=>n.split(".",1)[0],Yt=n=>n.translation_key??"";function Xt(n,s){let e=n.states[s]?.attributes;if(e?.restored===!0&&e.card_requires_live_entity===!0)return;let t=e?.card_section;if(typeof t!="string")return;let{card_role:i,card_motor:o,card_slot:r}=e;return{section:t,...typeof i=="string"?{role:i}:{},...typeof o=="string"?{motor:o}:{},...typeof r=="number"?{slot:r}:{}}}var Jt=(n,s)=>n.states[s]?.attributes.bed_side??n.states[s]?.attributes.side;function Gi(){return{motors:[],firmness:[],presets:[],presetSaves:[],memory:[],lights:{},massage:{buttons:[],numbers:[]},audio:{buttons:[],switches:[],selects:[],numbers:[],states:[]},climate:{entities:[],selects:[],numbers:[]},utility:[],utilityStates:[]}}function rt(n,s){return Object.values(n.entities).filter(e=>e.platform===j&&e.device_id&&s.includes(e.device_id)&&Ke(e.entity_id)==="select"&&Xt(n,e.entity_id)?.section==="motors").map(e=>[e.device_id,e.entity_id,n.states[e.entity_id]?.state]).sort()}function H(n,s,e){let t=Gi();if(!s||!n?.entities)return t;let i=()=>t.lights.mood??={selects:[],numbers:[]},o=Object.values(n.entities).filter(v=>v.device_id===s&&v.platform===j),r=new Map,a=v=>{let m=r.get(v);return m||(m={key:v},r.set(v,m)),m},l=(v,m,E,k)=>{let w=a(m);w[E]=v;let T=Ne(n,v,k??s);T&&(w.holdLease=T);let M=n.states[v]?.attributes,ee=M?.held_control,W=M?.hold_start_delay_ms,N=M?.hold_release_delay_ms,Y=typeof M?.hold_release_button_key=="string",L=Fe(n,v);T&&L&&(w.releaseButton=L),typeof ee=="string"&&typeof W=="number"&&Number.isFinite(W)&&W>=0&&typeof N=="number"&&Number.isFinite(N)&&N>=0&&k&&(!Y||L||T)&&M?.requires_confirmation!==!0&&(w.deviceId=k,w.holdEntityId=v,L&&(w.releaseButton=L),w.heldControls={...w.heldControls,[E]:{control:ee,startDelayMs:W,releaseDelayMs:N}});let te=M?.paired_hold_motor;M?.timed_move!==!1&&(te==="back"||te==="legs"||te==="lumbar")?w.timedMove={deviceId:s,motor:te,...M?.paired_hold_side==="both"?{side:"both"}:{}}:(m==="back"||m==="legs"||m==="lumbar")&&typeof ee=="string"&&!Y&&M?.timed_move!==!1&&(w.timedMove={deviceId:s,motor:m,...M?.bed_side==="both"?{side:"both"}:{}})},d=(v,m,E)=>{let k=a(m);k.cover=v;let w=n.states[v]?.attributes,T=w?.held_control_up,M=w?.held_control_down,ee=Fe(n,v);ee&&(k.releaseButton=ee);let W=Ne(n,v,E);if(W&&(k.holdLease=W),(w?.held_stop_scope==="motor"||w?.held_stop_scope==="side")&&(k.coverStopScope=w.held_stop_scope),w?.single_press===!0&&(k.singlePress=!0),typeof T=="string"&&typeof M=="string"&&(typeof w?.hold_release_button_key!="string"||ee||W)){let N=typeof w?.hold_lease_motor=="string"?w.hold_lease_motor:m;w?.timed_move!==!1&&(N==="back"||N==="legs"||N==="lumbar")&&(k.timedMove={deviceId:s,motor:N});let Y=w?.hold_start_delay_ms,L=w?.hold_release_delay_ms;if((w?.held_stop_scope==="motor"||w?.held_stop_scope==="side")&&E&&typeof Y=="number"&&Number.isFinite(Y)&&Y>=0&&typeof L=="number"&&Number.isFinite(L)&&L>=0){k.deviceId=E,k.holdEntityId=v;let te=w.hold_scoped_release===!0?{scopedRelease:!0}:{};k.heldControls={up:{control:T,startDelayMs:Y,releaseDelayMs:L,...te},down:{control:M,startDelayMs:Y,releaseDelayMs:L,...te}}}}},h=new Map,g=v=>{let m=h.get(v);return m||(m={slot:v},h.set(v,m)),m},u=t.lights,y=(v,m,E)=>v===void 0?m:m<v?(E(v),m):(E(m),v),f=(v,m)=>{m==="switch"?(u.switches??=[]).push(v):m==="number"?(u.numbers??=[]).push(v):m==="button"?(u.buttons??=[]).push(v):(u.states??=[]).push(v)},x=(v,m)=>(u[v]=y(u[v],m,E=>f(E,Ke(E))),u[v]===m),b=(v,m)=>{m==="button"?t.massage.buttons.push(v):m==="number"?t.massage.numbers.push(v):m==="select"?(t.massage.selects??=[]).push(v):m==="switch"?(t.massage.switches??=[]).push(v):(t.massage.states??=[]).push(v)},$=t.audio,C=(v,m)=>{m==="button"?$.buttons.push(v):m==="switch"?$.switches.push(v):m==="select"?$.selects.push(v):m==="number"?$.numbers.push(v):(m==="sensor"||m==="binary_sensor")&&$.states.push(v)},q=(v,m)=>{m==="number"?(t.utilityNumbers??=[]).push(v):m==="select"?(t.utilitySelects??=[]).push(v):m==="sensor"||m==="binary_sensor"?(t.utilityStates??=[]).push(v):m==="switch"?(t.utilitySwitches??=[]).push(v):t.utility.push(v)},D=[],Q=[];for(let v of o){let m=v.entity_id,E=Xt(n,m);if(!E||E.section==="hidden"||v.hidden&&!(E.section==="motors"&&E.role==="stop")||e&&Jt(n,m)!==e)continue;let k=Ke(m),{role:w}=E;switch(E.section){case"motors":if(w==="stop")t.stop=y(t.stop,m,T=>(t.extraStops??=[]).push(T));else if(k==="switch"||k==="select"){let T=k==="switch"?"synchro":"controlSide";t[T]=y(t[T],m,M=>(t.motorExtras??=[]).push(M))}else{if(E.motor===void 0)break;k==="cover"?d(m,E.motor,v.device_id):w==="up"||w==="down"?l(m,E.motor,w,v.device_id):w==="reference"?a(E.motor).reference=m:w==="estimate"?a(E.motor).estimate=m:k==="sensor"&&w!=="position"?a(E.motor).angle=m:a(E.motor).position=m}break;case"firmness":t.firmness.push(m);break;case"presets":(w==="save"?Q:D).push({key:Yt(v),id:m});break;case"memory":if(E.slot===void 0)break;w==="save"?g(E.slot).save=m:g(E.slot).goto=m;break;case"saved_positions":k==="button"&&w==="match"?(t.matchSides??=[]).push(m):k==="button"?t.estimateRemote=m:t.savedPositions=m;break;case"connection":w==="connect"?t.connect=m:w==="disconnect"?t.disconnect=m:t.connectivity=m;break;case"lighting":switch(w){case"state":x("state",m);break;case"level":x("level",m);break;case"toggle":x("toggle",m);break;case"cycle":x("cycle",m);break;case"timer":x("timer",m);break;case"timer_minutes":x("timerMinutes",m)&&(u.timerAppliesImmediately=!0);break;case"pending_timer_minutes":x("timerMinutes",m)&&(u.timerAppliesImmediately=!1);break;case"timer_toggle":x("timerToggle",m);break;case"mood_toggle":i().toggle=y(i().toggle,m,T=>(i().buttons??=[]).push(T));break;case"mood":k==="select"?i().selects.push(m):k==="number"?i().numbers.push(m):(i().buttons??=[]).push(m);break;default:k==="light"?x("light",m):k==="switch"&&Yt(v)==="under_bed_lights"?x("switch",m):k==="binary_sensor"?x("state",m):k==="select"?x("timer",m):f(m,k)}break;case"massage":w==="timer"&&k!=="button"?t.massage.timer=y(t.massage.timer,m,T=>b(T,Ke(T))):b(m,k);break;case"audio":k==="button"&&(w==="previous"||w==="play_pause"||w==="next"||w==="volume_down"||w==="volume_up")||k==="number"&&w==="volume"?$[w]=y($[w],m,T=>C(T,k)):k==="media_player"?$.player=y($.player,m,T=>$.states.push(T)):C(m,k);break;case"climate":k==="select"?t.climate.selects.push(m):k==="number"?t.climate.numbers.push(m):t.climate.entities.push(m);break;case"utility":q(m,k);break}}let _e=[...r.keys()],De=[...qt.filter(v=>r.has(v)),..._e.filter(v=>!qt.includes(v)).sort()];t.motors=De.map(v=>r.get(v)).filter(v=>v.cover||v.up||v.down||v.angle||v.position),!u.light&&!u.switch&&u.switches?.length===1&&(u.switch=u.switches[0],u.switches=void 0);let Lt=v=>{let m=Wt.indexOf(v);return m<0?Wt.length:m},Dt=v=>v.sort((m,E)=>Lt(m.key)-Lt(E.key)||(m.key<E.key?-1:m.key>E.key?1:0)||(m.id<E.id?-1:m.id>E.id?1:0)).map(m=>m.id);return t.presets=Dt(D),t.presetSaves=Dt(Q),t.matchSides?.sort(),t.memory=[...h.values()].filter(v=>v.goto||v.save).sort((v,m)=>v.slot-m.slot),t}function Ue(n,s){return!s||!n?.entities?!1:Object.values(n.entities).some(e=>e.device_id===s&&e.platform===j&&n.states[e.entity_id]?.attributes.bed_side==="both")}function ce(n,s){if(!s||!n?.devices)return[];let e=i=>(G(n,i)??i).toLowerCase(),t=i=>{for(let o of Object.values(n.entities??{})){if(o.device_id!==i||o.platform!=="adjustable_bed")continue;let r=Jt(n,o.entity_id);if(r==="left")return 0;if(r==="right")return 1}return 2};return Object.values(n.devices).filter(i=>(i.parent_device_id??i.via_device_id)===s).map(i=>i.id).sort((i,o)=>t(i)-t(o)||e(i).localeCompare(e(o)))}function be(n,s){if(!s||!n?.devices)return s;let e=n.devices[s]?.parent_device_id??n.devices[s]?.via_device_id;return e&&n.devices[e]&&ce(n,e).length?e:s}function X(n){let s=n.lights;return n.motors.length===0&&!n.synchro&&!n.controlSide&&n.firmness.length===0&&n.presets.length===0&&n.presetSaves.length===0&&n.memory.length===0&&!n.stop&&!n.extraStops?.length&&!n.motorExtras?.length&&!n.connect&&!n.disconnect&&!n.connectivity&&!we(s)&&!s.state&&n.massage.buttons.length===0&&n.massage.numbers.length===0&&!n.massage.selects?.length&&!n.massage.states?.length&&!n.massage.switches?.length&&!n.massage.timer&&ye(n.audio).length===0&&n.climate.entities.length===0&&n.climate.selects.length===0&&n.climate.numbers.length===0&&n.utility.length===0&&!n.utilityNumbers?.length&&!n.utilitySelects?.length&&!n.utilityStates?.length&&!n.utilitySwitches?.length&&!n.savedPositions}function ye(n){return[n.player,n.previous,n.play_pause,n.next,n.volume,n.volume_down,n.volume_up,...n.buttons,...n.switches,...n.selects,...n.numbers,...n.states].filter(s=>s!==void 0)}function we(n){return!!(n.light||n.switch||n.switches?.length||n.level||n.toggle||n.numbers?.length||n.buttons?.length||n.states?.length||n.cycle||n.timer||n.timerMinutes||n.timerToggle||n.mood?.toggle||n.mood?.selects.length||n.mood?.numbers.length||n.mood?.buttons?.length)}function de(n,s){for(let e of n.motors)e.cover||(e.nameFrom=s.flatMap(t=>t.motors).find(t=>t.key===e.key&&t.cover)?.cover)}var Zt={"action.on":"On","action.off":"Off","action.close":"Close","action.confirm":"{action}? This replaces the saved preset.","action.confirm_send":"Send {action} to the bed?","confirm.solace_confirm_explicit_save":"Save the bed\u2019s current position? This can replace a saved position.","confirm.solace_confirm_save_or_clear":"Change this saved position? A saved position will be cleared. An empty position will store the bed\u2019s current position.","confirm.logicdata_confirm_reset_memory":"Reset all saved positions on the bed? This replaces your saved positions with the defaults.","confirm.emma_motion_confirm_reset":"Reset the mattress to its factory settings? This erases your adjustments, and it needs up to 5 minutes before it is ready again.","confirm.emma_motion_confirm_remove":"Remove every other phone paired with the mattress? The Emma app says the device in use stays paired, but that has not been verified, so Home Assistant may have to pair again.","confirm.smatic_confirm_recalibrate":"Recalibrate the mattress? It moves, and the firmness of both zones may change. You cannot change the firmness until it has finished.","editor.open_dialog":"Open full card in a dialog","editor.show_percentage_graphic":"Draw percentage positions (schematic)","editor.show_lumbar_graphic":"Show a separate lumbar section","editor.show_graphic_labels":"Show labels beneath the graphic","section.position":"Position","section.firmness":"Firmness","section.presets":"Presets","section.memory":"Memory","section.lighting":"Lighting","lighting.floor":"Floor light","lighting.mood":"Mood light","lighting.timer_pending":"Timer changes apply with the next floor-light command.","section.massage":"Massage","section.audio":"Audio","audio.previous":"Previous track","audio.play":"Play","audio.pause":"Pause","audio.next":"Next track","audio.volume_down":"Volume down","audio.volume_up":"Volume up","section.utility":"Utility","section.climate":"Climate","section.connection":"Connection","section.bluetooth":"Bluetooth","action.stop":"Stop","action.stop_all":"Stop all","tap.moving_up":"Moving up \xB7 tap to stop","tap.moving_down":"Moving down \xB7 tap to stop","motor.tv_lift":"TV lift","motor.back":"Back","motor.legs":"Legs","motor.head":"Head","motor.feet":"Feet","motor.lumbar":"Lumbar","motor.pillow":"Pillow","motor.neck":"Neck","motor.tilt":"Tilt","motor.hip":"Hip","motor.bed_height":"Bed height","motor.stair":"Stair","motor.head_feet":"Head + feet","motor.both":"Back and legs","motor.all_motors":"All motors","motor.waist":"Waist","motor.head_tilt":"Head tilt","motor.head_end_tilt":"Head end tilt","motor.foot_end_tilt":"Foot end tilt","motor.head_side_a":"Side A head","motor.head_side_b":"Side B head","motor.headrest":"Headrest","motor.mid_body":"Mid-body","motor.t_flat":"T-flat","motor.main_motor":"Main motor","motor.storage_lift":"Storage lift","motor.extra":"Extra motor","motor.upper_section":"Upper section","motor.lower_section":"Lower section","motor.lounge":"Lounge","motor.zero_gravity":"Zero gravity","motor.lumbar_pillow":"Lumbar and pillow","motor.pillow_lumbar_tilt":"Pillow and lumbar tilt","motor.pillow_2":"Pillow 2","motor.motor_1":"Motor 1","motor.motor_2":"Motor 2","motor.motor_3":"Motor 3","motor.motor_4":"Motor 4","motor.motor_5":"Motor 5","motor.motor_6":"Motor 6","motor.motor_7":"Motor 7","motor.motors_1_2":"Motors 1 and 2","motor.motors_2_3":"Motors 2 and 3","motor.motors_3_4":"Motors 3 and 4","motor.control_1":"Control 1","motor.control_2":"Control 2","motor.control_3":"Control 3","motor.control_4":"Control 4","motor.control_5":"Control 5","status.connected":"Connected","status.connecting":"Connecting","status.idle":"Idle, reconnects when needed","status.disconnected":"Disconnected","memory.set":"Save\u2026","memory.cancel":"Cancel","memory.set_hint":"Tap a position to store the bed's current position there.","card.default_name":"Adjustable Bed","card.no_device":"Select a bed device in the card settings.","card.device_missing":"This bed is no longer in Home Assistant. Pick the bed again in the card settings.","card.no_entities":"This device exposes no bed controls yet. Connect the bed and try again.","editor.device_id":"Bed device","editor.name":"Card title (optional)","editor.sections":"Sections","editor.memory_group":"Memory options","editor.show_graphic":"Bed angle graphic","editor.show_motors":"Position controls","editor.show_firmness":"Firmness","editor.show_presets":"Presets","editor.move_up":"Move up","editor.move_down":"Move down","editor.show_memory":"Memory","editor.memory_save":"Allow saving positions","editor.memory_slots":"Memory positions shown","editor.motors_group":"Motors","editor.tap_to_move":"Tap to start and stop movement","editor.tap_to_move_hint":"Tap an arrow to start. Tap any arrow or Stop to end. Movement stops by itself after at most 30 seconds.","editor.show_lighting":"Lighting","editor.show_massage":"Massage","editor.show_audio":"Audio","editor.show_climate":"Climate","editor.show_connection":"Connection controls","card.both_sides":"Both sides","card.left_side":"Left","card.right_side":"Right","combined.lights":"Both under-bed lights","combined.on":"On","combined.off":"Off","combined.mixed":"One side on","sync.label":"Match both to","sync.incomplete":"Some positions could not be synchronized.","compact.open":"Open full bed view","compact.target":"Side","compact.target_missing":"Choose an available action target in the card settings.","compact.no_position":"Position feedback unavailable","editor.layout":"Layout","editor.layout_full":"Full card","editor.layout_compact":"Compact card","editor.recipe_hint":"Apply a compact starting point, then customize the options below.","editor.recipe_glance":"Glance only","editor.recipe_quick":"Quick actions","editor.recipe_controls":"Compact controls","editor.compact_appearance":"Compact appearance","editor.compact_controls":"Compact controls","editor.compact_actions":"Quick actions and order","editor.compact_actions_hint":"Choose presets or memory recalls. Only actions supported by the selected side appear. Stop is added automatically.","editor.compact_stop_hint":"Stop remains available with movement controls and stops movement started by this card, including after changing sides.","editor.actions_auto":"Automatic favourites","editor.compact_labels":"Side readouts","editor.labels_angles":"Names and positions","editor.labels_names":"Names only","editor.labels_none":"None","editor.show_header":"Title","editor.show_side_selector":"Side selector","editor.default_target":"Side to control","editor.animate":"Animate position changes","editor.navigation_path":"Full view path (optional)","editor.show_utility":"Utility","editor.compact_connection":"Connection status","card.both":"Both","section.saved_positions":"Saved positions","editor.show_saved_positions":"Saved positions","estimate.readout":"\u2248 {percent}%","estimate.readout_was":"Was \u2248 {percent}%","estimate.unknown":"Unknown","estimate.not_calibrated":"Not calibrated","estimate.chip_estimated":"Estimated","estimate.chip_unconfirmed":"Unconfirmed","estimate.chip_unknown":"Unknown","estimate.alert_calibrate":"Estimated positions are on but not calibrated yet.","estimate.calibrate_now":"Calibrate now","estimate.alert_unconfirmed":"Position unconfirmed after restart. Last estimate: {values}. Saved positions are paused until you confirm.","estimate.alert_unknown":"Position unknown: {reason}. Saved positions are paused until you set the reference.","estimate.reason_not_referenced":"no reference is set yet","estimate.reason_restart":"Home Assistant restarted","estimate.reason_failed_move":"a movement failed","estimate.reason_untracked_move":"the bed moved in a way that is not timed","estimate.reason_hardware_preset":"a hardware preset or memory moved the bed","estimate.reason_remote":"you reported using the remote","estimate.reason_connection_lost":"the connection dropped during a movement","estimate.unchanged":"It hasn't moved","estimate.set_reference":"Set reference\u2026","estimate.edit":"Edit","estimate.done":"Done","estimate.edit_hint":"Tap a position to rename, move, update or delete it.","estimate.save":"Save\u2026","estimate.footer":"Estimated from movement time. Remote use is not seen.","estimate.scope_both":"Both sides","estimate.scope_left":"Left only","estimate.scope_right":"Right only","estimate.recalled":"Moved to {name} (estimated)","estimate.ref_title":"Set reference","estimate.ref_text":"Choose how to get a known position. The bed never moves on its own to recover.","estimate.ref_lowering":"The lowering has finished. Check that the motors are fully lowered, then confirm.","estimate.ref_flat":"Fully lowered now","estimate.ref_flat_detail":"{motors} are fully down. Sets them to 0%.","estimate.ref_lower":"Lower fully, then I confirm","estimate.ref_lower_detail":"Moves down for the full travel time plus a margin. You confirm it is fully lowered afterwards.","estimate.ref_only":"Only the {motor}","estimate.ref_only_detail":"The other motors keep their estimate.","estimate.ref_lower_start":"Lower","estimate.ref_confirm":"Confirm fully lowered","estimate.save_title":"Save current position","estimate.name":"Name","estimate.create_button":"Also create a button entity","estimate.create_button_detail":"For automations and voice.","estimate.save_note":"Recall moves each motor for the calculated time. Expect a few percent difference.","estimate.save_confirm":"Save","estimate.edit_title":'Edit "{name}"',"estimate.saved":"Saved","estimate.now":"Now","estimate.update_blocked":'"Update to current" needs every side it covers confirmed. Set a reference first.',"estimate.delete":"Delete","estimate.update":"Update to current","estimate.move_earlier":"Move earlier","estimate.move_later":"Move later","estimate.ref_lowering_running":"The bed is lowering past its full travel time. Wait until it has stopped, or press Stop.","editor.configure_dialog":"Configure dialog full card","editor.dialog_configuration":"Dialog full card","editor.dialog_configuration_hint":"These full-card settings apply only inside the dialog. The compact card keeps its own settings.","editor.back_to_compact":"Back to compact configuration","compact.target_fixed":"Controls: {side}","estimate.ref_flat_detail_one":"{motors} is fully down. Sets it to 0%.","action.motor_up":"{motor} up","action.motor_down":"{motor} down","action.motor_stop":"Stop {motor}","card.memory_slot":"Memory {slot}","card.picker_name":"Adjustable Bed Card","card.picker_description":"Control an adjustable bed: position, presets, memory, lighting and massage.","editor.graphic_group":"Bed graphic"};var Qt={"action.on":"P\xE5","action.off":"Av","action.close":"Lukk","action.confirm":"{action}? Dette erstatter den lagrede posisjonen.","action.confirm_send":"Vil du sende {action} til sengen?","confirm.logicdata_confirm_reset_memory":"Tilbakestille alle lagrede posisjoner p\xE5 sengen? De lagrede posisjonene dine erstattes med standardposisjonene.","confirm.emma_motion_confirm_reset":"Tilbakestille madrassen til fabrikkinnstillinger? Justeringene dine slettes, og det tar opptil 5 minutter f\xF8r den er klar igjen.","confirm.emma_motion_confirm_remove":"Fjerne alle andre telefoner som er paret med madrassen? Emma-appen sier at enheten i bruk forblir paret, men det er ikke bekreftet, s\xE5 Home Assistant kan m\xE5tte pares p\xE5 nytt.","confirm.smatic_confirm_recalibrate":"Kalibrere madrassen p\xE5 nytt? Den beveger seg, og fastheten i begge sonene kan endre seg. Du kan ikke endre fastheten f\xF8r den er ferdig.","editor.open_dialog":"\xC5pne hele kortet i en dialog","editor.show_percentage_graphic":"Vis prosentposisjoner (skjematisk)","editor.show_lumbar_graphic":"Vis en egen korsryggseksjon","editor.show_graphic_labels":"Vis etiketter under grafikken","section.position":"Posisjon","section.firmness":"Fasthet","section.presets":"Forh\xE5ndsvalg","section.memory":"Minne","section.lighting":"Belysning","lighting.floor":"Gulvbelysning","lighting.mood":"Stemningslys","lighting.timer_pending":"Timerendringer brukes ved neste kommando for gulvbelysningen.","section.massage":"Massasje","section.audio":"Lyd","audio.previous":"Forrige spor","audio.play":"Spill av","audio.pause":"Pause","audio.next":"Neste spor","audio.volume_down":"Lavere volum","audio.volume_up":"H\xF8yere volum","section.utility":"Verkt\xF8y","section.climate":"Klima","section.connection":"Tilkobling","section.bluetooth":"Bluetooth","action.stop":"Stopp","action.stop_all":"Stopp alt","tap.moving_up":"Beveger seg opp \xB7 trykk for \xE5 stoppe","tap.moving_down":"Beveger seg ned \xB7 trykk for \xE5 stoppe","motor.back":"Rygg","motor.legs":"Ben","motor.head":"Hode","motor.feet":"F\xF8tter","motor.lumbar":"Korsrygg","motor.pillow":"Pute","motor.neck":"Nakke","motor.tilt":"Vipp","motor.hip":"Hofte","motor.bed_height":"Sengeh\xF8yde","motor.stair":"Trinn","motor.head_feet":"Hode og f\xF8tter","motor.both":"Rygg og ben","motor.all_motors":"Alle motorer","motor.waist":"Midje","motor.head_tilt":"Hodevipp","motor.head_end_tilt":"Vipp i hodeenden","motor.foot_end_tilt":"Vipp i fotenden","motor.head_side_a":"Hode side A","motor.head_side_b":"Hode side B","motor.headrest":"Hodest\xF8tte","motor.mid_body":"Midtparti","motor.t_flat":"T-flat","motor.main_motor":"Hovedmotor","motor.storage_lift":"Oppbevaringsl\xF8ft","motor.extra":"Ekstra motor","motor.upper_section":"\xD8vre del","motor.lower_section":"Nedre del","motor.lounge":"Lounge","motor.zero_gravity":"Nullgravitasjon","motor.lumbar_pillow":"Korsrygg og pute","motor.pillow_lumbar_tilt":"Pute- og korsryggvipp","motor.pillow_2":"Pute 2","motor.motor_1":"Motor 1","motor.motor_2":"Motor 2","motor.motor_3":"Motor 3","motor.motor_4":"Motor 4","motor.motor_5":"Motor 5","motor.motor_6":"Motor 6","motor.motor_7":"Motor 7","motor.motors_1_2":"Motor 1 og 2","motor.motors_2_3":"Motor 2 og 3","motor.motors_3_4":"Motor 3 og 4","motor.control_1":"Kontroll 1","motor.control_2":"Kontroll 2","motor.control_3":"Kontroll 3","motor.control_4":"Kontroll 4","motor.control_5":"Kontroll 5","status.connected":"Tilkoblet","status.connecting":"Kobler til","status.idle":"Hvilemodus, kobler til ved behov","status.disconnected":"Frakoblet","memory.set":"Lagre\u2026","memory.cancel":"Avbryt","memory.set_hint":"Trykk p\xE5 en posisjon for \xE5 lagre sengens n\xE5v\xE6rende posisjon der.","card.default_name":"Justerbar seng","card.no_device":"Velg en sengenhet i kortinnstillingene.","card.device_missing":"Denne sengen finnes ikke lenger i Home Assistant. Velg sengen p\xE5 nytt i kortinnstillingene.","card.no_entities":"Denne enheten har ingen sengekontroller enn\xE5. Koble til sengen og pr\xF8v igjen.","editor.device_id":"Sengenhet","editor.name":"Korttittel (valgfritt)","editor.sections":"Seksjoner","editor.memory_group":"Minnevalg","editor.show_graphic":"Vinkelgrafikk","editor.show_motors":"Posisjonskontroller","editor.show_firmness":"Fasthet","editor.show_presets":"Forh\xE5ndsvalg","editor.move_up":"Flytt opp","editor.move_down":"Flytt ned","editor.show_memory":"Minne","editor.memory_save":"Tillat lagring av posisjoner","editor.memory_slots":"Minneposisjoner som vises","editor.motors_group":"Motorer","editor.tap_to_move":"Trykk for \xE5 starte og stoppe bevegelse","editor.tap_to_move_hint":"Trykk p\xE5 en pil for \xE5 starte. Trykk p\xE5 en pil eller Stopp for \xE5 avslutte. Bevegelsen stopper av seg selv etter maks 30 sekunder.","editor.show_lighting":"Belysning","editor.show_massage":"Massasje","editor.show_audio":"Lyd","editor.show_climate":"Klima","editor.show_connection":"Tilkoblingskontroller","card.both_sides":"Begge sider","card.left_side":"Venstre","card.right_side":"H\xF8yre","combined.lights":"Begge sengelys","combined.on":"P\xE5","combined.off":"Av","combined.mixed":"\xC9n side p\xE5","sync.label":"Synkroniser begge til","sync.incomplete":"Noen posisjoner kunne ikke synkroniseres.","compact.open":"\xC5pne full sengevisning","compact.target":"Side","compact.target_missing":"Velg et tilgjengelig m\xE5l for handlinger i kortinnstillingene.","compact.no_position":"Posisjonsdata er utilgjengelige","editor.layout":"Utforming","editor.layout_full":"Fullt kort","editor.layout_compact":"Kompakt kort","editor.recipe_hint":"Velg et kompakt utgangspunkt, og tilpass valgene nedenfor.","editor.recipe_glance":"Kun oversikt","editor.recipe_quick":"Hurtighandlinger","editor.recipe_controls":"Kompakte kontroller","editor.compact_appearance":"Kompakt utseende","editor.compact_controls":"Kompakte kontroller","editor.compact_actions":"Hurtighandlinger og rekkef\xF8lge","editor.compact_actions_hint":"Velg forh\xE5ndsinnstillinger eller minneposisjoner. Bare handlinger for den valgte siden vises. Stopp legges til automatisk.","editor.compact_stop_hint":"Stopp vises sammen med bevegelseskontroller og stopper bevegelser startet fra dette kortet, ogs\xE5 etter sidebytte.","editor.actions_auto":"Automatiske favoritter","editor.compact_labels":"Sideinformasjon","editor.labels_angles":"Navn og posisjoner","editor.labels_names":"Bare navn","editor.labels_none":"Ingen","editor.show_header":"Tittel","editor.show_side_selector":"Sidevelger","editor.default_target":"Side som styres","editor.animate":"Animer posisjonsendringer","editor.navigation_path":"Sti til full visning (valgfritt)","editor.show_utility":"Verkt\xF8y","editor.compact_connection":"Tilkoblingsstatus","card.both":"Begge","section.saved_positions":"Lagrede posisjoner","editor.show_saved_positions":"Lagrede posisjoner","estimate.readout":"\u2248 {percent} %","estimate.readout_was":"Var \u2248 {percent} %","estimate.unknown":"Ukjent","estimate.not_calibrated":"Ikke kalibrert","estimate.chip_estimated":"Ansl\xE5tt","estimate.chip_unconfirmed":"Ubekreftet","estimate.chip_unknown":"Ukjent","estimate.alert_calibrate":"Ansl\xE5tte posisjoner er sl\xE5tt p\xE5, men ikke kalibrert enn\xE5.","estimate.calibrate_now":"Kalibrer n\xE5","estimate.alert_unconfirmed":"Posisjonen er ubekreftet etter omstart. Siste anslag: {values}. Lagrede posisjoner er satt p\xE5 pause til du bekrefter.","estimate.alert_unknown":"Posisjonen er ukjent: {reason}. Lagrede posisjoner er satt p\xE5 pause til du setter referansen.","estimate.reason_not_referenced":"ingen referanse er satt enn\xE5","estimate.reason_restart":"Home Assistant startet p\xE5 nytt","estimate.reason_failed_move":"en bevegelse mislyktes","estimate.reason_untracked_move":"sengen beveget seg uten tidtaking","estimate.reason_hardware_preset":"en forh\xE5ndsinnstilling eller et minne i sengen flyttet den","estimate.reason_remote":"du meldte at fjernkontrollen ble brukt","estimate.reason_connection_lost":"forbindelsen falt ut under en bevegelse","estimate.unchanged":"Den har ikke flyttet seg","estimate.set_reference":"Sett referanse\u2026","estimate.edit":"Rediger","estimate.done":"Ferdig","estimate.edit_hint":"Trykk p\xE5 en posisjon for \xE5 gi den nytt navn, flytte, oppdatere eller slette den.","estimate.save":"Lagre\u2026","estimate.footer":"Ansl\xE5tt fra bevegelsestid. Bruk av fjernkontrollen registreres ikke.","estimate.scope_both":"Begge sider","estimate.scope_left":"Bare venstre","estimate.scope_right":"Bare h\xF8yre","estimate.recalled":"Flyttet til {name} (ansl\xE5tt)","estimate.ref_title":"Sett referanse","estimate.ref_text":"Velg hvordan du f\xE5r en kjent posisjon. Sengen flytter seg aldri av seg selv for \xE5 finne den igjen.","estimate.ref_lowering":"Senkingen er ferdig. Sjekk at sengen ligger helt flatt, og bekreft.","estimate.ref_flat":"Sengen er flat n\xE5","estimate.ref_flat_detail":"{motors} er helt nede. Setter dem til 0 %.","estimate.ref_lower":"Senk til flat, s\xE5 bekrefter jeg","estimate.ref_lower_detail":"Senker i hele bevegelsestiden pluss en margin. Du bekrefter etterp\xE5 at den er flat.","estimate.ref_only":"Bare {motor}","estimate.ref_only_detail":"De andre motorene beholder anslaget sitt.","estimate.ref_lower_start":"Senk","estimate.ref_confirm":"Bekreft flat","estimate.save_title":"Lagre n\xE5v\xE6rende posisjon","estimate.name":"Navn","estimate.create_button":"Lag ogs\xE5 en knappeentitet","estimate.create_button_detail":"For automasjoner og tale.","estimate.save_note":"Henting flytter hver motor i den beregnede tiden. Regn med noen prosent avvik.","estimate.save_confirm":"Lagre","estimate.edit_title":"Rediger \xAB{name}\xBB","estimate.saved":"Lagret","estimate.now":"N\xE5","estimate.update_blocked":"\xABOppdater til n\xE5v\xE6rende\xBB krever at alle sidene den dekker er bekreftet. Sett en referanse f\xF8rst.","estimate.delete":"Slett","estimate.update":"Oppdater til n\xE5v\xE6rende","estimate.move_earlier":"Flytt fram","estimate.move_later":"Flytt bak","estimate.ref_lowering_running":"Sengen senkes lenger enn hele bevegelsestiden. Vent til den har stoppet, eller trykk Stopp.","editor.configure_dialog":"Konfigurer fullt kort i dialogen","editor.dialog_configuration":"Fullt kort i dialogen","editor.dialog_configuration_hint":"Disse innstillingene gjelder bare det fulle kortet i dialogen. Det kompakte kortet beholder sine egne innstillinger.","editor.back_to_compact":"Tilbake til kompakt konfigurasjon","compact.target_fixed":"Styrer: {side}","estimate.ref_flat_detail_one":"{motors} er helt nede. Setter den til 0 %.","action.motor_up":"{motor} opp","action.motor_down":"{motor} ned","action.motor_stop":"Stopp {motor}","card.memory_slot":"Minne {slot}","card.picker_name":"Adjustable Bed-kort","card.picker_description":"Styr en justerbar seng: posisjon, forh\xE5ndsvalg, minne, lys og massasje.","motor.tv_lift":"TV-heis","editor.graphic_group":"Sengegrafikk"};var se={en:Zt,nb:Qt};function Ii(n){let s=(n||"en").toLowerCase(),e=s.split("-")[0];return se[s]?se[s]:se[e]?se[e]:e==="nn"||e==="no"?se.nb:se.en}function _(n,s,e){return Ie(n?.locale?.language||n?.language,s,e)}function Ie(n,s,e){let i=Ii(n)[s]??se.en[s]??s;if(e)for(let[o,r]of Object.entries(e))i=i.replace(`{${o}}`,r);return i}var at="adjustable-bed-card";function Vi(){return typeof document<"u"?document.documentElement.lang||navigator.language:void 0}var ei=n=>({type:at,name:Ie(n,"card.picker_name"),description:Ie(n,"card.picker_description"),preview:!0,documentationURL:"https://github.com/kristofferR/ha-adjustable-bed",getEntitySuggestion:(s,e)=>{let t=s.entities[e];return t?.platform!==j||!t.device_id?null:{config:{type:`custom:${at}`,device_id:t.device_id}}}});function qi(n,s=Vi()){let e=n.customCards??=[],t=e.findIndex(i=>i.type===at);t===-1?e.push(ei(s)):e[t]=ei(s)}function Ve(n,s,e=window.customElements){e.get(n)||e.define(n,s)}typeof window<"u"&&qi(window);var qe=globalThis,We=qe.ShadowRoot&&(qe.ShadyCSS===void 0||qe.ShadyCSS.nativeShadow)&&"adoptedStyleSheets"in Document.prototype&&"replace"in CSSStyleSheet.prototype,lt=Symbol(),ti=new WeakMap,$e=class{constructor(s,e,t){if(this._$cssResult$=!0,t!==lt)throw Error("CSSResult is not constructable. Use `unsafeCSS` or `css` instead.");this.cssText=s,this.t=e}get styleSheet(){let s=this.o,e=this.t;if(We&&s===void 0){let t=e!==void 0&&e.length===1;t&&(s=ti.get(e)),s===void 0&&((this.o=s=new CSSStyleSheet).replaceSync(this.cssText),t&&ti.set(e,s))}return s}toString(){return this.cssText}},ii=n=>new $e(typeof n=="string"?n:n+"",void 0,lt),xe=(n,...s)=>{let e=n.length===1?n[0]:s.reduce((t,i,o)=>t+(r=>{if(r._$cssResult$===!0)return r.cssText;if(typeof r=="number")return r;throw Error("Value passed to 'css' function must be a 'css' function result: "+r+". Use 'unsafeCSS' to pass non-literal values, but take care to ensure page security.")})(i)+n[o+1],n[0]);return new $e(e,n,lt)},si=(n,s)=>{if(We)n.adoptedStyleSheets=s.map(e=>e instanceof CSSStyleSheet?e:e.styleSheet);else for(let e of s){let t=document.createElement("style"),i=qe.litNonce;i!==void 0&&t.setAttribute("nonce",i),t.textContent=e.cssText,n.appendChild(t)}},ct=We?n=>n:n=>n instanceof CSSStyleSheet?(s=>{let e="";for(let t of s.cssRules)e+=t.cssText;return ii(e)})(n):n;var{is:Wi,defineProperty:Yi,getOwnPropertyDescriptor:Xi,getOwnPropertyNames:Ji,getOwnPropertySymbols:Zi,getPrototypeOf:Qi}=Object,Ye=globalThis,oi=Ye.trustedTypes,es=oi?oi.emptyScript:"",ts=Ye.reactiveElementPolyfillSupport,ke=(n,s)=>n,Ee={toAttribute(n,s){switch(s){case Boolean:n=n?es:null;break;case Object:case Array:n=n==null?n:JSON.stringify(n)}return n},fromAttribute(n,s){let e=n;switch(s){case Boolean:e=n!==null;break;case Number:e=n===null?null:Number(n);break;case Object:case Array:try{e=JSON.parse(n)}catch{e=null}}return e}},Xe=(n,s)=>!Wi(n,s),ni={attribute:!0,type:String,converter:Ee,reflect:!1,useDefault:!1,hasChanged:Xe};Symbol.metadata??=Symbol("metadata"),Ye.litPropertyMetadata??=new WeakMap;var U=class extends HTMLElement{static addInitializer(s){this._$Ei(),(this.l??=[]).push(s)}static get observedAttributes(){return this.finalize(),this._$Eh&&[...this._$Eh.keys()]}static createProperty(s,e=ni){if(e.state&&(e.attribute=!1),this._$Ei(),this.prototype.hasOwnProperty(s)&&((e=Object.create(e)).wrapped=!0),this.elementProperties.set(s,e),!e.noAccessor){let t=Symbol(),i=this.getPropertyDescriptor(s,t,e);i!==void 0&&Yi(this.prototype,s,i)}}static getPropertyDescriptor(s,e,t){let{get:i,set:o}=Xi(this.prototype,s)??{get(){return this[e]},set(r){this[e]=r}};return{get:i,set(r){let a=i?.call(this);o?.call(this,r),this.requestUpdate(s,a,t)},configurable:!0,enumerable:!0}}static getPropertyOptions(s){return this.elementProperties.get(s)??ni}static _$Ei(){if(this.hasOwnProperty(ke("elementProperties")))return;let s=Qi(this);s.finalize(),s.l!==void 0&&(this.l=[...s.l]),this.elementProperties=new Map(s.elementProperties)}static finalize(){if(this.hasOwnProperty(ke("finalized")))return;if(this.finalized=!0,this._$Ei(),this.hasOwnProperty(ke("properties"))){let e=this.properties,t=[...Ji(e),...Zi(e)];for(let i of t)this.createProperty(i,e[i])}let s=this[Symbol.metadata];if(s!==null){let e=litPropertyMetadata.get(s);if(e!==void 0)for(let[t,i]of e)this.elementProperties.set(t,i)}this._$Eh=new Map;for(let[e,t]of this.elementProperties){let i=this._$Eu(e,t);i!==void 0&&this._$Eh.set(i,e)}this.elementStyles=this.finalizeStyles(this.styles)}static finalizeStyles(s){let e=[];if(Array.isArray(s)){let t=new Set(s.flat(1/0).reverse());for(let i of t)e.unshift(ct(i))}else s!==void 0&&e.push(ct(s));return e}static _$Eu(s,e){let t=e.attribute;return t===!1?void 0:typeof t=="string"?t:typeof s=="string"?s.toLowerCase():void 0}constructor(){super(),this._$Ep=void 0,this.isUpdatePending=!1,this.hasUpdated=!1,this._$Em=null,this._$Ev()}_$Ev(){this._$ES=new Promise(s=>this.enableUpdating=s),this._$AL=new Map,this._$E_(),this.requestUpdate(),this.constructor.l?.forEach(s=>s(this))}addController(s){(this._$EO??=new Set).add(s),this.renderRoot!==void 0&&this.isConnected&&s.hostConnected?.()}removeController(s){this._$EO?.delete(s)}_$E_(){let s=new Map,e=this.constructor.elementProperties;for(let t of e.keys())this.hasOwnProperty(t)&&(s.set(t,this[t]),delete this[t]);s.size>0&&(this._$Ep=s)}createRenderRoot(){let s=this.shadowRoot??this.attachShadow(this.constructor.shadowRootOptions);return si(s,this.constructor.elementStyles),s}connectedCallback(){this.renderRoot??=this.createRenderRoot(),this.enableUpdating(!0),this._$EO?.forEach(s=>s.hostConnected?.())}enableUpdating(s){}disconnectedCallback(){this._$EO?.forEach(s=>s.hostDisconnected?.())}attributeChangedCallback(s,e,t){this._$AK(s,t)}_$ET(s,e){let t=this.constructor.elementProperties.get(s),i=this.constructor._$Eu(s,t);if(i!==void 0&&t.reflect===!0){let o=(t.converter?.toAttribute!==void 0?t.converter:Ee).toAttribute(e,t.type);this._$Em=s,o==null?this.removeAttribute(i):this.setAttribute(i,o),this._$Em=null}}_$AK(s,e){let t=this.constructor,i=t._$Eh.get(s);if(i!==void 0&&this._$Em!==i){let o=t.getPropertyOptions(i),r=typeof o.converter=="function"?{fromAttribute:o.converter}:o.converter?.fromAttribute!==void 0?o.converter:Ee;this._$Em=i;let a=r.fromAttribute(e,o.type);this[i]=a??this._$Ej?.get(i)??a,this._$Em=null}}requestUpdate(s,e,t,i=!1,o){if(s!==void 0){let r=this.constructor;if(i===!1&&(o=this[s]),t??=r.getPropertyOptions(s),!((t.hasChanged??Xe)(o,e)||t.useDefault&&t.reflect&&o===this._$Ej?.get(s)&&!this.hasAttribute(r._$Eu(s,t))))return;this.C(s,e,t)}this.isUpdatePending===!1&&(this._$ES=this._$EP())}C(s,e,{useDefault:t,reflect:i,wrapped:o},r){t&&!(this._$Ej??=new Map).has(s)&&(this._$Ej.set(s,r??e??this[s]),o!==!0||r!==void 0)||(this._$AL.has(s)||(this.hasUpdated||t||(e=void 0),this._$AL.set(s,e)),i===!0&&this._$Em!==s&&(this._$Eq??=new Set).add(s))}async _$EP(){this.isUpdatePending=!0;try{await this._$ES}catch(e){Promise.reject(e)}let s=this.scheduleUpdate();return s!=null&&await s,!this.isUpdatePending}scheduleUpdate(){return this.performUpdate()}performUpdate(){if(!this.isUpdatePending)return;if(!this.hasUpdated){if(this.renderRoot??=this.createRenderRoot(),this._$Ep){for(let[i,o]of this._$Ep)this[i]=o;this._$Ep=void 0}let t=this.constructor.elementProperties;if(t.size>0)for(let[i,o]of t){let{wrapped:r}=o,a=this[i];r!==!0||this._$AL.has(i)||a===void 0||this.C(i,void 0,o,a)}}let s=!1,e=this._$AL;try{s=this.shouldUpdate(e),s?(this.willUpdate(e),this._$EO?.forEach(t=>t.hostUpdate?.()),this.update(e)):this._$EM()}catch(t){throw s=!1,this._$EM(),t}s&&this._$AE(e)}willUpdate(s){}_$AE(s){this._$EO?.forEach(e=>e.hostUpdated?.()),this.hasUpdated||(this.hasUpdated=!0,this.firstUpdated(s)),this.updated(s)}_$EM(){this._$AL=new Map,this.isUpdatePending=!1}get updateComplete(){return this.getUpdateComplete()}getUpdateComplete(){return this._$ES}shouldUpdate(s){return!0}update(s){this._$Eq&&=this._$Eq.forEach(e=>this._$ET(e,this[e])),this._$EM()}updated(s){}firstUpdated(s){}};U.elementStyles=[],U.shadowRootOptions={mode:"open"},U[ke("elementProperties")]=new Map,U[ke("finalized")]=new Map,ts?.({ReactiveElement:U}),(Ye.reactiveElementVersions??=[]).push("2.1.2");var ft=globalThis,ri=n=>n,Je=ft.trustedTypes,ai=Je?Je.createPolicy("lit-html",{createHTML:n=>n}):void 0,ui="$lit$",J=`lit$${Math.random().toFixed(9).slice(2)}$`,mi="?"+J,is=`<${mi}>`,re=document,Te=()=>re.createComment(""),Ce=n=>n===null||typeof n!="object"&&typeof n!="function",_t=Array.isArray,ss=n=>_t(n)||typeof n?.[Symbol.iterator]=="function",dt=`[ \t
\f\r]`,Se=/<(?:(!--|\/[^a-zA-Z])|(\/?[a-zA-Z][^>\s]*)|(\/?$))/g,li=/-->/g,ci=/>/g,oe=RegExp(`>|${dt}(?:([^\\s"'>=/]+)(${dt}*=${dt}*(?:[^ \t
\f\r"'\`<>=]|("|')|))|$)`,"g"),di=/'/g,pi=/"/g,gi=/^(?:script|style|textarea|title)$/i,vt=n=>(s,...e)=>({_$litType$:n,strings:s,values:e}),p=vt(1),I=vt(2),Rs=vt(3),ae=Symbol.for("lit-noChange"),c=Symbol.for("lit-nothing"),hi=new WeakMap,ne=re.createTreeWalker(re,129);function fi(n,s){if(!_t(n)||!n.hasOwnProperty("raw"))throw Error("invalid template strings array");return ai!==void 0?ai.createHTML(s):s}var os=(n,s)=>{let e=n.length-1,t=[],i,o=s===2?"<svg>":s===3?"<math>":"",r=Se;for(let a=0;a<e;a++){let l=n[a],d,h,g=-1,u=0;for(;u<l.length&&(r.lastIndex=u,h=r.exec(l),h!==null);)u=r.lastIndex,r===Se?h[1]==="!--"?r=li:h[1]!==void 0?r=ci:h[2]!==void 0?(gi.test(h[2])&&(i=RegExp("</"+h[2],"g")),r=oe):h[3]!==void 0&&(r=oe):r===oe?h[0]===">"?(r=i??Se,g=-1):h[1]===void 0?g=-2:(g=r.lastIndex-h[2].length,d=h[1],r=h[3]===void 0?oe:h[3]==='"'?pi:di):r===pi||r===di?r=oe:r===li||r===ci?r=Se:(r=oe,i=void 0);let y=r===oe&&n[a+1].startsWith("/>")?" ":"";o+=r===Se?l+is:g>=0?(t.push(d),l.slice(0,g)+ui+l.slice(g)+J+y):l+J+(g===-2?a:y)}return[fi(n,o+(n[e]||"<?>")+(s===2?"</svg>":s===3?"</math>":"")),t]},Me=class n{constructor({strings:s,_$litType$:e},t){let i;this.parts=[];let o=0,r=0,a=s.length-1,l=this.parts,[d,h]=os(s,e);if(this.el=n.createElement(d,t),ne.currentNode=this.el.content,e===2||e===3){let g=this.el.content.firstChild;g.replaceWith(...g.childNodes)}for(;(i=ne.nextNode())!==null&&l.length<a;){if(i.nodeType===1){if(i.hasAttributes())for(let g of i.getAttributeNames())if(g.endsWith(ui)){let u=h[r++],y=i.getAttribute(g).split(J),f=/([.?@])?(.*)/.exec(u);l.push({type:1,index:o,name:f[2],strings:y,ctor:f[1]==="."?ht:f[1]==="?"?ut:f[1]==="@"?mt:he}),i.removeAttribute(g)}else g.startsWith(J)&&(l.push({type:6,index:o}),i.removeAttribute(g));if(gi.test(i.tagName)){let g=i.textContent.split(J),u=g.length-1;if(u>0){i.textContent=Je?Je.emptyScript:"";for(let y=0;y<u;y++)i.append(g[y],Te()),ne.nextNode(),l.push({type:2,index:++o});i.append(g[u],Te())}}}else if(i.nodeType===8)if(i.data===mi)l.push({type:2,index:o});else{let g=-1;for(;(g=i.data.indexOf(J,g+1))!==-1;)l.push({type:7,index:o}),g+=J.length-1}o++}}static createElement(s,e){let t=re.createElement("template");return t.innerHTML=s,t}};function pe(n,s,e=n,t){if(s===ae)return s;let i=t!==void 0?e._$Co?.[t]:e._$Cl,o=Ce(s)?void 0:s._$litDirective$;return i?.constructor!==o&&(i?._$AO?.(!1),o===void 0?i=void 0:(i=new o(n),i._$AT(n,e,t)),t!==void 0?(e._$Co??=[])[t]=i:e._$Cl=i),i!==void 0&&(s=pe(n,i._$AS(n,s.values),i,t)),s}var pt=class{constructor(s,e){this._$AV=[],this._$AN=void 0,this._$AD=s,this._$AM=e}get parentNode(){return this._$AM.parentNode}get _$AU(){return this._$AM._$AU}u(s){let{el:{content:e},parts:t}=this._$AD,i=(s?.creationScope??re).importNode(e,!0);ne.currentNode=i;let o=ne.nextNode(),r=0,a=0,l=t[0];for(;l!==void 0;){if(r===l.index){let d;l.type===2?d=new Ae(o,o.nextSibling,this,s):l.type===1?d=new l.ctor(o,l.name,l.strings,this,s):l.type===6&&(d=new gt(o,this,s)),this._$AV.push(d),l=t[++a]}r!==l?.index&&(o=ne.nextNode(),r++)}return ne.currentNode=re,i}p(s){let e=0;for(let t of this._$AV)t!==void 0&&(t.strings!==void 0?(t._$AI(s,t,e),e+=t.strings.length-2):t._$AI(s[e])),e++}},Ae=class n{get _$AU(){return this._$AM?._$AU??this._$Cv}constructor(s,e,t,i){this.type=2,this._$AH=c,this._$AN=void 0,this._$AA=s,this._$AB=e,this._$AM=t,this.options=i,this._$Cv=i?.isConnected??!0}get parentNode(){let s=this._$AA.parentNode,e=this._$AM;return e!==void 0&&s?.nodeType===11&&(s=e.parentNode),s}get startNode(){return this._$AA}get endNode(){return this._$AB}_$AI(s,e=this){s=pe(this,s,e),Ce(s)?s===c||s==null||s===""?(this._$AH!==c&&this._$AR(),this._$AH=c):s!==this._$AH&&s!==ae&&this._(s):s._$litType$!==void 0?this.$(s):s.nodeType!==void 0?this.T(s):ss(s)?this.k(s):this._(s)}O(s){return this._$AA.parentNode.insertBefore(s,this._$AB)}T(s){this._$AH!==s&&(this._$AR(),this._$AH=this.O(s))}_(s){this._$AH!==c&&Ce(this._$AH)?this._$AA.nextSibling.data=s:this.T(re.createTextNode(s)),this._$AH=s}$(s){let{values:e,_$litType$:t}=s,i=typeof t=="number"?this._$AC(s):(t.el===void 0&&(t.el=Me.createElement(fi(t.h,t.h[0]),this.options)),t);if(this._$AH?._$AD===i)this._$AH.p(e);else{let o=new pt(i,this),r=o.u(this.options);o.p(e),this.T(r),this._$AH=o}}_$AC(s){let e=hi.get(s.strings);return e===void 0&&hi.set(s.strings,e=new Me(s)),e}k(s){_t(this._$AH)||(this._$AH=[],this._$AR());let e=this._$AH,t,i=0;for(let o of s)i===e.length?e.push(t=new n(this.O(Te()),this.O(Te()),this,this.options)):t=e[i],t._$AI(o),i++;i<e.length&&(this._$AR(t&&t._$AB.nextSibling,i),e.length=i)}_$AR(s=this._$AA.nextSibling,e){for(this._$AP?.(!1,!0,e);s!==this._$AB;){let t=ri(s).nextSibling;ri(s).remove(),s=t}}setConnected(s){this._$AM===void 0&&(this._$Cv=s,this._$AP?.(s))}},he=class{get tagName(){return this.element.tagName}get _$AU(){return this._$AM._$AU}constructor(s,e,t,i,o){this.type=1,this._$AH=c,this._$AN=void 0,this.element=s,this.name=e,this._$AM=i,this.options=o,t.length>2||t[0]!==""||t[1]!==""?(this._$AH=Array(t.length-1).fill(new String),this.strings=t):this._$AH=c}_$AI(s,e=this,t,i){let o=this.strings,r=!1;if(o===void 0)s=pe(this,s,e,0),r=!Ce(s)||s!==this._$AH&&s!==ae,r&&(this._$AH=s);else{let a=s,l,d;for(s=o[0],l=0;l<o.length-1;l++)d=pe(this,a[t+l],e,l),d===ae&&(d=this._$AH[l]),r||=!Ce(d)||d!==this._$AH[l],d===c?s=c:s!==c&&(s+=(d??"")+o[l+1]),this._$AH[l]=d}r&&!i&&this.j(s)}j(s){s===c?this.element.removeAttribute(this.name):this.element.setAttribute(this.name,s??"")}},ht=class extends he{constructor(){super(...arguments),this.type=3}j(s){this.element[this.name]=s===c?void 0:s}},ut=class extends he{constructor(){super(...arguments),this.type=4}j(s){this.element.toggleAttribute(this.name,!!s&&s!==c)}},mt=class extends he{constructor(s,e,t,i,o){super(s,e,t,i,o),this.type=5}_$AI(s,e=this){if((s=pe(this,s,e,0)??c)===ae)return;let t=this._$AH,i=s===c&&t!==c||s.capture!==t.capture||s.once!==t.once||s.passive!==t.passive,o=s!==c&&(t===c||i);i&&this.element.removeEventListener(this.name,this,t),o&&this.element.addEventListener(this.name,this,s),this._$AH=s}handleEvent(s){typeof this._$AH=="function"?this._$AH.call(this.options?.host??this.element,s):this._$AH.handleEvent(s)}},gt=class{constructor(s,e,t){this.element=s,this.type=6,this._$AN=void 0,this._$AM=e,this.options=t}get _$AU(){return this._$AM._$AU}_$AI(s){pe(this,s)}};var ns=ft.litHtmlPolyfillSupport;ns?.(Me,Ae),(ft.litHtmlVersions??=[]).push("3.3.3");var _i=(n,s,e)=>{let t=e?.renderBefore??s,i=t._$litPart$;if(i===void 0){let o=e?.renderBefore??null;t._$litPart$=i=new Ae(s.insertBefore(Te(),o),o,void 0,e??{})}return i._$AI(n),i};var bt=globalThis,z=class extends U{constructor(){super(...arguments),this.renderOptions={host:this},this._$Do=void 0}createRenderRoot(){let s=super.createRenderRoot();return this.renderOptions.renderBefore??=s.firstChild,s}update(s){let e=this.render();this.hasUpdated||(this.renderOptions.isConnected=this.isConnected),super.update(s),this._$Do=_i(e,this.renderRoot,this.renderOptions)}connectedCallback(){super.connectedCallback(),this._$Do?.setConnected(!0)}disconnectedCallback(){super.disconnectedCallback(),this._$Do?.setConnected(!1)}render(){return ae}};z._$litElement$=!0,z.finalized=!0,bt.litElementHydrateSupport?.({LitElement:z});var rs=bt.litElementPolyfillSupport;rs?.({LitElement:z});(bt.litElementVersions??=[]).push("4.2.2");var Re=n=>Math.max(0,Math.min(75,n)),ue=n=>`is-${n.angle===void 0?"unknown":n.feedback??"measured"}`,vi=n=>n.angle===void 0?"?":n.readout??`${Math.round(n.angle)}\xB0`;function bi(n){let s=n.middle?122:150,e=n.middle?178:150,t=Re(n.middle?.angle??0)/75*28;return{upperTransform:`rotate(${Re(n.upper.angle??0)} ${s} 70)`,lowerTransform:`rotate(${-Re(n.lower.angle??0)} ${e} 70)`,upperWidth:s-42,lowerX:e,lowerWidth:258-e,middlePath:`M 125 58 C 137 ${58-t} 163 ${58-t} 175 58 L 175 76 C 163 ${76-t} 137 ${76-t} 125 76 Z`}}function yt(n,s="theme"){let e=bi(n),t=e.upperTransform,i=e.lowerTransform,o=(r,a)=>n.stackLabels&&a.label?I`<text x=${r} y="124" text-anchor="middle" class="bed-graphic-label"><tspan
        x=${r}>${a.label}</tspan><tspan x=${r} dy="14">${vi(a)}</tspan></text>`:I`<text x=${r} y="128" text-anchor="middle" class="bed-graphic-label">${`${a.label?`${a.label} `:""}${vi(a)}`}</text>`;return I`
    <svg
      class="bed-graphic bed-graphic-${s} ${n.moving?"is-moving":""}"
      viewBox=${n.stackLabels?"0 -44 300 190":"0 -44 300 180"}
      role="img"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="abSingleMattress" x1="0" y1="0" x2="0" y2="1">
          <stop class="bed-mattress-stop" offset="0%" stop-opacity="1" />
          <stop class="bed-mattress-stop" offset="100%" stop-opacity="0.84" />
        </linearGradient>
        <linearGradient id="abSingleFrame" x1="0" y1="0" x2="0" y2="1">
          <stop class="bed-frame-stop" offset="0%" stop-opacity="0.88" />
          <stop class="bed-frame-stop" offset="100%" stop-opacity="0.58" />
        </linearGradient>
      </defs>

      <!-- frame + legs -->
      <rect class="bed-frame" x="30" y="78" width="240" height="8" rx="4" fill="url(#abSingleFrame)" />
      <rect class="bed-frame" x="34" y="83" width="6" height="24" rx="3" fill="url(#abSingleFrame)" />
      <rect class="bed-frame" x="260" y="83" width="6" height="24" rx="3" fill="url(#abSingleFrame)" />

      <g class="bed-side-layer" fill="url(#abSingleMattress)">
        <!-- foot panel (right of hinge) -->
        <g class="bed-panel ${ue(n.lower)}" transform=${i}>
          <rect class="bed-surface" x=${e.lowerX} y="58" width=${e.lowerWidth} height="18" rx="6" />
        </g>

        <!-- head/back panel (left of hinge) with pillow -->
        <g class="bed-panel ${ue(n.upper)}" transform=${t}>
          <rect class="bed-surface" x="42" y="58" width=${e.upperWidth} height="18" rx="6" />
          <rect class="bed-surface bed-pillow" x="50" y="49" width="40" height="11" rx="5" />
        </g>
        ${n.middle?I`<g class="bed-panel bed-lumbar-panel ${ue(n.middle)}">
          <path class="bed-surface" d=${e.middlePath} />
        </g>`:""}
      </g>

      ${n.showLabels!==!1?I`
      ${o(n.middle?80:86,n.upper)}
      ${n.middle?o(150,n.middle):""}
      ${o(n.middle?220:214,n.lower)}
      `:""}
    </svg>
  `}function wt(n){let s=(e,t)=>{let i=bi(t);return I`
    <g
      class="dual-bed-side dual-bed-side-${e} ${t.moving?"is-moving":""}"
      fill=${`url(#abDual${e==="left"?"Left":"Right"})`}
    >
      <g
        class="dual-bed-panel ${ue(t.lower)}"
        transform=${i.lowerTransform}
      >
        <rect class="dual-bed-surface" x=${i.lowerX} y="58" width=${i.lowerWidth} height="18" rx="6" />
      </g>
      <g
        class="dual-bed-panel ${ue(t.upper)}"
        transform=${i.upperTransform}
      >
        <rect class="dual-bed-surface" x="42" y="58" width=${i.upperWidth} height="18" rx="6" />
        <rect class="dual-bed-surface dual-bed-pillow" x="50" y="49" width="40" height="11" rx="5" />
      </g>
      ${t.middle?I`<g class="dual-bed-panel bed-lumbar-panel ${ue(t.middle)}">
        <path class="dual-bed-surface" d=${i.middlePath} />
      </g>`:""}
    </g>
  `};return I`
    <svg
      class="bed-graphic dual-bed-graphic ${n.left.moving||n.right.moving?"is-moving":""}"
      viewBox="0 -44 300 160"
      role="img"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="abDualFrame" x1="0" y1="0" x2="0" y2="1">
          <stop class="bed-frame-stop" offset="0%" stop-opacity="0.88" />
          <stop class="bed-frame-stop" offset="100%" stop-opacity="0.58" />
        </linearGradient>
        <linearGradient id="abDualLeft" x1="0" y1="0" x2="0" y2="1">
          <stop class="dual-bed-left-stop" offset="0%" stop-opacity="1" />
          <stop class="dual-bed-left-stop" offset="100%" stop-opacity="0.84" />
        </linearGradient>
        <linearGradient id="abDualRight" x1="0" y1="0" x2="0" y2="1">
          <stop class="dual-bed-right-stop" offset="0%" stop-opacity="1" />
          <stop class="dual-bed-right-stop" offset="100%" stop-opacity="0.84" />
        </linearGradient>
      </defs>
      <rect class="dual-bed-frame" x="30" y="78" width="240" height="8" rx="4" fill="url(#abDualFrame)" />
      <rect class="dual-bed-frame" x="34" y="83" width="6" height="24" rx="3" fill="url(#abDualFrame)" />
      <rect class="dual-bed-frame" x="260" y="83" width="6" height="24" rx="3" fill="url(#abDualFrame)" />
      ${s("right",n.right)}
      ${s("left",n.left)}
    </svg>
  `}var yi=n=>typeof n=="number"&&Number.isFinite(n)?n:void 0;function Pe(n,s){let e=s.estimate,t=e?n?.states[e]:void 0;if(!e||!t)return;let i=t.attributes,o=typeof i.bed_side=="string"?i.bed_side:void 0;if(t.state==="unavailable")return{motor:s.key,entityId:e,state:"not_calibrated",side:o};let r=i.estimate_state,a=r==="tracking"||r==="unconfirmed"||r==="unknown"?r:"unknown",l=Number.parseFloat(t.state);return{motor:s.key,entityId:e,state:a,percent:a==="tracking"&&Number.isFinite(l)?l:yi(i.last_estimate),reason:typeof i.estimate_reason=="string"?i.estimate_reason:void 0,maxAngle:yi(i.max_angle),side:o}}function me(n,s){return s.flatMap(e=>{let t=Pe(n,e);return t?[t]:[]})}function Z(n,s){let e=n.percent===void 0?void 0:`${Math.round(n.percent)}`;return n.state==="tracking"&&e!==void 0?s("estimate.readout",{percent:e}):n.state==="unconfirmed"&&e!==void 0?s("estimate.readout_was",{percent:e}):n.state==="not_calibrated"?s("estimate.not_calibrated"):s("estimate.unknown")}function $t(n){if(n.length!==0)return n.some(s=>s.state==="unknown"||s.state==="not_calibrated")?"unknown":n.some(s=>s.state==="unconfirmed")?"unconfirmed":"estimated"}function wi(n){if(n.some(t=>t.state==="not_calibrated"))return{kind:"calibrate"};let s=n.filter(t=>t.state==="unknown");if(s.length)return{kind:"unknown",reason:s[0].reason};let e=n.filter(t=>t.state==="unconfirmed");if(e.length)return{kind:"unconfirmed",estimates:e}}function xt(n,s){let e=s?n?.states[s]?.attributes.positions:void 0;return Array.isArray(e)?e.flatMap(t=>{if(!t||typeof t!="object")return[];let{id:i,name:o,button:r,beds:a}=t;return typeof i!="string"||typeof o!="string"||!a||typeof a!="object"?[]:[{id:i,name:o,button:r!==!1,beds:a}]}):[]}function kt(n,s){return n.filter(e=>{let t=Object.keys(e.beds);return t.length>0&&t.every(i=>s.includes(i))})}function $i(n){let s=Object.keys(n.beds);return s.includes("left")&&s.includes("right")?"both":s.includes("left")?"left":s.includes("right")?"right":"bed"}function xi(n,s){let e=Object.entries(n.beds);return e.length>0&&e.every(([t,i])=>{let o=s[t]??[],r=Object.keys(i);return r.length>0&&r.every(a=>o.find(l=>l.motor===a)?.state==="tracking")})}function ki(n,s){return Array.isArray(n)&&n.length>0&&s.length===2&&s.every(e=>n.every(t=>e.find(i=>i.motor===t)?.state==="tracking"))}function Ze(n){return n.length>0&&n.every(s=>s.state==="tracking")}function Ei(n){if(!(!n||n.state!=="tracking")&&!(n.percent===void 0||n.maxAngle===void 0))return n.percent/100*n.maxAngle}function He(n){let s=n.find(i=>i.key==="back"||i.key==="head"),e=n.find(i=>i.key==="legs"||i.key==="feet"),t=n.find(i=>i.key==="lumbar");return s&&e?{upper:s,lower:e,...t?{middle:t}:{}}:void 0}function Si(n,s,e=!1){let t=n.motors.filter(o=>{let r=o.angle??o.position,a=s.states[r??""]?.attributes.unit_of_measurement;return a==="\xB0"||e&&a==="%"}),i=n.motors.filter(o=>{let r=s.states[o.estimate??""];return r!==void 0&&(e||typeof r.attributes.max_angle=="number")});return He(t)!==void 0||He(i)!==void 0}function Qe(n,s=!1){if(!s)return n;let e=He(n);if(!e?.middle)return n;let t=[e.upper,e.middle,e.lower];return[...t,...n.filter(i=>!t.includes(i))]}function Ti(n){let s=Math.max(0,Math.min(100,n));return{angle:s*.75,readout:`${Math.round(s)}%`}}function Ci(n,s,e=!1){let t=n.angle??n.position,i=s.states[t??""],o=i?.attributes.unit_of_measurement;if(o!=="\xB0"&&o!=="%"||o==="%"&&!e)return;let r=i.state.trim();if(r==="")return;let a=Number(r);if(Number.isFinite(a))return o==="\xB0"?{angle:a}:Ti(a)}function Et(n,s,e){if(!n)return;if(!s){let o=Ei(n);return o===void 0?void 0:{angle:o,readout:`\u2248 ${Math.round(Re(o))}\xB0`,feedback:"estimated"}}let{percent:t,state:i}=n;return t===void 0||i!=="tracking"&&i!=="unconfirmed"?{feedback:"unknown"}:{...Ti(t),readout:Z(n,e),feedback:i==="tracking"?"estimated":"unconfirmed"}}var et=n=>!!(n.cover||n.up||n.down),St=n=>n.motors.filter(s=>s.position&&!et(s)),Tt=n=>n.motors.some(et)||St(n).length>0||!!n.synchro||!!n.controlSide||!!n.stop||!!n.extraStops?.length||!!n.motorExtras?.length,Ct=n=>we(n.lights)||!!n.lights.state,Mt=n=>n.presets.length+n.presetSaves.length>0,At=({massage:n})=>n.buttons.length>0||n.numbers.length>0||!!n.selects?.length||!!n.switches?.length||!!n.states?.length||!!n.timer,Rt=n=>ye(n.audio).length>0,Pt=n=>n.utility.length>0||!!n.utilitySwitches?.length||!!n.utilityNumbers?.length||!!n.utilitySelects?.length||!!n.utilityStates?.length,Ht=({climate:n})=>[...n.entities,...n.selects,...n.numbers];function Be(n,s,e){return{graphic:Si(n,s,e?.show_percentage_graphic===!0),motors:Tt(n),firmness:n.firmness.length>0,presets:Mt(n),saved_positions:!!n.savedPositions,memory:n.memory.length>0,lighting:Ct(n),massage:At(n),audio:Rt(n),utility:Pt(n),climate:Ht(n).length>0,connection:!!(n.connect||n.disconnect)}}var as={attribute:!0,type:String,converter:Ee,reflect:!1,hasChanged:Xe},ls=(n=as,s,e)=>{let{kind:t,metadata:i}=e,o=globalThis.litPropertyMetadata.get(i);if(o===void 0&&globalThis.litPropertyMetadata.set(i,o=new Map),t==="setter"&&((n=Object.create(n)).wrapped=!0),o.set(e.name,n),t==="accessor"){let{name:r}=e;return{set(a){let l=s.get.call(this);s.set.call(this,a),this.requestUpdate(r,l,n,!0,a)},init(a){return a!==void 0&&this.C(r,void 0,n,a),a}}}if(t==="setter"){let{name:r}=e;return function(a){let l=this[r];s.call(this,a),this.requestUpdate(r,l,n,!0,a)}}throw Error("Unsupported decorator location: "+t)};function ge(n){return(s,e)=>typeof e=="object"?ls(n,s,e):((t,i,o)=>{let r=i.hasOwnProperty(o);return i.constructor.createProperty(o,t),r?Object.getOwnPropertyDescriptor(i,o):void 0})(n,s,e)}function P(n){return ge({...n,state:!0,attribute:!1})}var Ai=["glance","quick","controls"],Ri=Object.fromEntries(K.map(n=>[`show_${n}`,!0])),Pi={name:"",show_header:!0,animate:!0,show_graphic_labels:!0,show_percentage_graphic:!1,show_lumbar_graphic:!1,...Ri,section_order:[],memory_save:!0,memory_slots:[],tap_to_move:!1};function it(n){return{...n,show_header:!0,...Ri,...n.dialog_config,type:n.type,device_id:n.device_id,layout:"full",open_dialog:!1,navigation_path:void 0,dialog_config:void 0}}function Hi(n,s){let e={...n,layout:"compact",show_header:!0,show_graphic:!0,compact_labels:s==="glance"?"names":"angles",show_side_selector:!0,show_motors:s==="controls",show_lighting:!1,show_connection:!1,animate:!0};return s==="glance"?e.compact_actions=[]:delete e.compact_actions,e}function Bi(n,s){return[...s.presets,...s.memory.flatMap(e=>e.goto?[e.goto]:[])].flatMap(e=>{let t=n.entities[e]?.translation_key;return t?[{key:t,entityId:e}]:[]})}function Mi(n,s){let e=n.entities[s],t=n.states[s]?.attributes.bed_side;return Object.values(n.entities).some(i=>i.entity_id!==s&&i.device_id===e?.device_id&&i.translation_key===e?.translation_key&&n.states[i.entity_id]?.attributes.bed_side===t)}function Li(n,s,e){if(!e.includes(".")){let l=[...s].reverse();return l.find(d=>d.key===e)??l.find(d=>d.key.replace(/_(left|right|both)$/,"")===e)}let t=s.find(l=>l.entityId===e);if(t)return t;let i=n.entities[e]?.translation_key,o=s.filter(l=>l.key===i),r=S(n,e),a=o.find(l=>S(n,l.entityId)===r);return a||(o.length===1&&!Mi(n,e)&&!Mi(n,o[0].entityId)?o[0]:void 0)}function fe(n,s,e){let t=Bi(n,s);if(e){let r=e.flatMap(a=>{let l=Li(n,t,a);return l?[l]:[]});return r.filter((a,l)=>r.findIndex(d=>d.entityId===a.entityId)===l)}let i=t.find(r=>r.key==="preset_flat"),o=t.find(r=>r.key.startsWith("preset_memory_"))??t.find(r=>r!==i);return[i,o].filter(r=>r!==void 0)}function Bt(n,s,e,t){let i=[],o=l=>i.find(({action:d,sideOptions:h})=>Li(n,h,l)?.entityId===d.entityId),r=e?[e,...s.filter(l=>l!==e)]:s;for(let l of r){let d=Bi(n,l.bed);for(let h of d)o(h.entityId)||i.push({action:h,sideOptions:d})}let a=(t??(e?fe(n,e.bed).map(l=>l.entityId):[])).flatMap(l=>{let d=o(l);return d?[d.action.entityId]:[]});return{options:i.map(({action:l})=>l),selected:[...new Set(a)]}}function Le(n){return n.stop?[n.stop]:n.motors.flatMap(s=>s.cover?[s.cover]:[])}function st(n){if(!(!n||!n.startsWith("/")||/^\/[/\\]/.test(n)||/[\\\s]/.test(n)))return n}function V(n,s){let e=be(n,s),t=ce(n,e);if(e&&t.length){let i=t.map(r=>({key:r,label:G(n,r)??r,bed:H(n,r)})),o=H(n,e);return de(o,i.map(r=>r.bed)),[{key:"both",label:_(n,"card.both_sides"),bed:o},...i]}if(Ue(n,s)){let i=["both","left","right"].map(o=>({key:o,label:_(n,`card.${o==="both"?"both_sides":`${o}_side`}`),bed:H(n,s,o)}));return de(i[0].bed,[i[1].bed,i[2].bed]),i}return[{key:"both",label:_(n,"card.both_sides"),bed:H(n,s)}]}var Di="5.2.1";var cs="M7.41 15.41 12 10.83l4.59 4.58L18 14l-6-6-6 6z",ds="M7.41 8.59 12 13.17l4.59-4.58L18 10l-6 6-6-6z",ps=(n,s)=>n.length===s.length&&n.every((e,t)=>e===s[t]),le=class extends z{constructor(){super(...arguments);this._editingDialog=!1;this._computeLabel=e=>_(this.hass,`editor.${e.name}`)}get _config(){return this._editingDialog&&this._rootConfig?it(this._rootConfig):this._rootConfig}setConfig(e){this._rootConfig=e,(e.layout!=="compact"||!e.open_dialog)&&(this._editingDialog=!1)}_bed(){let e=this._config?.device_id;if(!this.hass||!e)return;let t=V(this.hass,e).map(r=>r.bed),i=t[0];if(!i)return;let o=new Map;for(let r of t)for(let a of r.memory){let l=o.get(a.slot);o.set(a.slot,{slot:a.slot,goto:l?.goto??a.goto,save:l?.save??a.save})}return{...i,memory:[...o.values()].sort((r,a)=>r.slot-a.slot)}}_presentKeys(e){let t=this.hass?V(this.hass,this._config?.device_id).map(i=>i.bed):[e];return K.filter(i=>t.some(o=>Be(o,this.hass,this._config)[i]))}_orderedKeys(e){let t=this._presentKeys(e),o=(this._config?.section_order??[]).filter(a=>t.includes(a)),r=t.filter(a=>!o.includes(a));return[...o,...r]}_memorySlots(e){return e?e.memory.map(t=>t.slot):[]}_slotLabel(e){let t=e.goto??e.save,i=_(this.hass,"card.memory_slot",{slot:String(e.slot)});return t?S(this.hass,t,i):i}_savedActionIds(e){let t=e.compact_actions;if(!this.hass||!Array.isArray(t)||t.every(l=>typeof l!="string"||l.includes(".")))return t;let i=V(this.hass,e.device_id),o=i.find(l=>l.key===(e.default_target??"both"));if(!t.every(l=>typeof l=="string"))return t;let r=Bt(this.hass,i,o,t).selected;if(r.length!==new Set(t).size)return t;let a=l=>fe(this.hass,l.bed,t).map(d=>d.entityId).join()===fe(this.hass,l.bed,r).map(d=>d.entityId).join();return i.every(a)?r:t}_emit(e){if(e.type=e.type??"custom:adjustable-bed-card",e.name||delete e.name,this._editingDialog||(e.compact_actions=this._savedActionIds(e)),e.compact_actions===void 0&&delete e.compact_actions,this._editingDialog&&this._rootConfig){let t=Object.fromEntries(Object.entries(Pi).map(([i,o])=>[i,e[i]??o]));e={...this._rootConfig,dialog_config:{...this._rootConfig.dialog_config,...t}}}this.dispatchEvent(new CustomEvent("config-changed",{detail:{config:e},bubbles:!0,composed:!0}))}get _cfg(){return{...this._config??{}}}_deviceSchema(){return this._editingDialog?[{name:"name",selector:{text:{}}}]:[{name:"device_id",required:!0,selector:{device:{integration:"adjustable_bed"}}},{name:"name",selector:{text:{}}}]}_deviceChanged(e){e.stopPropagation();let t=e.detail.value,i=this._cfg;this._editingDialog||(i.device_id!==t.device_id&&delete i.default_target,i.device_id=t.device_id||void 0),t.name?i.name=t.name:delete i.name,this._emit(i)}_toggleSection(e,t){let i=this._cfg;t?delete i[`show_${e}`]:i[`show_${e}`]=!1,this._emit(i)}_moveSection(e,t,i){let o=this._orderedKeys(e),r=o.indexOf(t),a=r+i;if(r<0||a<0||a>=o.length)return;[o[r],o[a]]=[o[a],o[r]];let l=this._cfg;ps(o,this._presentKeys(e))?delete l.section_order:l.section_order=o,this._emit(l)}_setMemorySave(e){let t=this._cfg;e?delete t.memory_save:t.memory_save=!1,this._emit(t)}_slotChecked(e){let t=this._config?.memory_slots;return!t||!t.length||t.map(Number).includes(e)}_toggleSlot(e,t,i){let o=this._memorySlots(e),r=this._config?.memory_slots,a=r&&r.length?r.map(Number):[...o];i?a.includes(t)||a.push(t):a=a.filter(d=>d!==t),a.sort((d,h)=>d-h);let l=this._cfg;a.length===o.length?delete l.memory_slots:l.memory_slots=a,this._emit(l)}_sectionsGroup(e){let t=this._orderedKeys(e);return t.length?p`
      <div class="group">
        <div class="group-title">${_(this.hass,"editor.sections")}</div>
        ${t.map((i,o)=>{let r=this._config?.[`show_${i}`]!==!1;return p`
            <div class="row">
              <div class="reorder">
                <button
                  class="icon-btn"
                  ?disabled=${o===0}
                  @click=${()=>this._moveSection(e,i,-1)}
                  title=${_(this.hass,"editor.move_up")}
                  aria-label=${_(this.hass,"editor.move_up")}
                >
                  <svg viewBox="0 0 24 24"><path d=${cs}></path></svg>
                </button>
                <button
                  class="icon-btn"
                  ?disabled=${o===t.length-1}
                  @click=${()=>this._moveSection(e,i,1)}
                  title=${_(this.hass,"editor.move_down")}
                  aria-label=${_(this.hass,"editor.move_down")}
                >
                  <svg viewBox="0 0 24 24"><path d=${ds}></path></svg>
                </button>
              </div>
              <ha-switch
                .checked=${r}
                @change=${a=>this._toggleSection(i,a.target.checked)}
              >${_(this.hass,`editor.show_${i}`)}</ha-switch>
            </div>
          `})}
      </div>
    `:c}_memoryGroup(e){if(!(e.memory.length>0&&this._config?.show_memory!==!1))return c;let i=e.memory.some(r=>r.save),o=e.memory.length>1;return!i&&!o?c:p`
      <div class="group">
        <div class="group-title">
          ${_(this.hass,"editor.memory_group")}
        </div>
        ${i?p`<div class="row">
                <ha-switch
                  .checked=${this._config?.memory_save!==!1}
                  @change=${r=>this._setMemorySave(r.target.checked)}
                >${_(this.hass,"editor.memory_save")}</ha-switch>
              </div>`:c}
        ${o?p`<div class="sub">
                <div class="sub-label">
                  ${_(this.hass,"editor.memory_slots")}
                </div>
                ${e.memory.map(r=>p`
                    <div class="row">
                      <ha-checkbox
                        .checked=${this._slotChecked(r.slot)}
                        @change=${a=>this._toggleSlot(e,r.slot,a.target.checked)}
                      >${this._slotLabel(r)}</ha-checkbox>
                    </div>
                  `)}
              </div>`:c}
      </div>
    `}_tapToMoveToggle(){return p`<div class="row">
        <ha-switch .checked=${this._config?.tap_to_move===!0}
          @change=${e=>this._setOption("tap_to_move",e.target.checked||void 0)}
        >${_(this.hass,"editor.tap_to_move")}</ha-switch>
      </div>
      <p class="hint">${_(this.hass,"editor.tap_to_move_hint")}</p>`}_motorsGroup(e){return this._config?.show_motors===!1||!this._presentKeys(e).includes("motors")?c:p`<div class="group">
      <div class="group-title">${_(this.hass,"editor.motors_group")}</div>
      ${this._tapToMoveToggle()}
    </div>`}_setOption(e,t){this._emit({...this._cfg,[e]:t})}_compactToggle(e,t){return p`<div class="row">
      <ha-switch .checked=${this._config?.[e]??t}
        @change=${i=>this._setOption(e,i.target.checked)}
      >${_(this.hass,e==="show_connection"?"editor.compact_connection":`editor.${e}`)}</ha-switch>
    </div>`}_compactGroup(){let e=this._config,t=V(this.hass,e.device_id),i=t.find(l=>l.key===(e.default_target??"both")),{options:o,selected:r}=Bt(this.hass,t,i,e.compact_actions),a=[...r,...o.map(l=>l.entityId).filter(l=>!r.includes(l))];return p`
      <div class="group">
        <div class="group-title">${_(this.hass,"editor.compact_appearance")}</div>
        ${this._compactToggle("show_header",!0)}
        ${this._compactToggle("show_graphic",!0)}
        ${this._graphicOptions()}
        <label class="row"><span class="label">${_(this.hass,"editor.compact_labels")}</span>
          <select .value=${e.compact_labels??"angles"}
            @change=${l=>this._setOption("compact_labels",l.target.value)}>
            ${["angles","names","none"].map(l=>p`
              <option value=${l}>${_(this.hass,`editor.labels_${l}`)}</option>`)}
          </select>
        </label>
        ${this._compactToggle("animate",!0)}
        ${this._compactToggle("open_dialog",!1)}
        ${e.open_dialog?p`<div class="recipes">
          <button @click=${()=>{this._editingDialog=!0}}>
            ${_(this.hass,"editor.configure_dialog")}
          </button>
        </div>`:c}
        <label class="row path-row"><span class="label">${_(this.hass,"editor.navigation_path")}</span>
          <input type="text" .value=${e.navigation_path??""} placeholder="/dashboard/bed"
            @change=${l=>this._setOption("navigation_path",l.target.value||void 0)}>
        </label>
      </div>
      <div class="group">
        <div class="group-title">${_(this.hass,"editor.compact_controls")}</div>
        ${t.length>1||!i?p`
          ${this._compactToggle("show_side_selector",!0)}
          <label class="row"><span class="label">${_(this.hass,"editor.default_target")}</span>
            <select .value=${e.default_target??"both"}
              @change=${l=>this._setOption("default_target",l.target.value)}>
              ${i?c:p`<option value=${e.default_target}>${_(this.hass,"compact.target_missing")}</option>`}
              ${t.map(l=>p`<option value=${l.key}>${l.label}</option>`)}
            </select>
          </label>`:c}
        ${this._compactToggle("show_motors",!1)}
        ${e.show_motors===!0?this._tapToMoveToggle():c}
        ${this._compactToggle("show_lighting",!1)}
        ${this._compactToggle("show_connection",!1)}
        <p class="hint">${_(this.hass,"editor.compact_stop_hint")}</p>
      </div>
      <div class="group">
        <div class="group-title">${_(this.hass,"editor.compact_actions")}</div>
        <p class="hint">${_(this.hass,"editor.compact_actions_hint")}</p>
        <div class="recipes">
          <button @click=${()=>this._setOption("compact_actions",void 0)}>${_(this.hass,"editor.actions_auto")}</button>
          <button @click=${()=>this._setOption("compact_actions",[])}>${_(this.hass,"editor.labels_none")}</button>
        </div>
        ${a.map(l=>{let d=o.find(y=>y.entityId===l),h=r.includes(l),g=r.indexOf(l),u=y=>{let f=[...r];[f[g],f[g+y]]=[f[g+y],f[g]],this._setOption("compact_actions",f)};return p`<div class="row">
            <ha-checkbox .checked=${h} @change=${y=>this._setOption("compact_actions",y.target.checked?[...r,l]:r.filter(f=>f!==l))}
            >${S(this.hass,d.entityId)}</ha-checkbox>
            <button class="icon-btn" ?disabled=${!h||g===0}
              aria-label=${_(this.hass,"editor.move_up")} @click=${()=>u(-1)}>↑</button>
            <button class="icon-btn" ?disabled=${!h||g===r.length-1}
              aria-label=${_(this.hass,"editor.move_down")} @click=${()=>u(1)}>↓</button>
          </div>`})}
      </div>`}_layoutGroup(){return p`<div class="group">
      <label class="row"><span class="label">${_(this.hass,"editor.layout")}</span>
        <select .value=${this._config?.layout??"full"}
          @change=${e=>this._setOption("layout",e.target.value)}>
          <option value="full">${_(this.hass,"editor.layout_full")}</option>
          <option value="compact">${_(this.hass,"editor.layout_compact")}</option>
        </select>
      </label>
      <p class="hint">${_(this.hass,"editor.recipe_hint")}</p>
      <div class="recipes">${Ai.map(e=>p`
        <button @click=${()=>this._emit({...Hi(this._config,e)})}>
          ${_(this.hass,`editor.recipe_${e}`)}
        </button>`)}</div>
    </div>`}_graphicOptions(){let e=this._config;if(!this.hass||e.show_graphic===!1)return c;let t=V(this.hass,e.device_id),i=t.map(d=>d.bed),o=t.length>1?t.filter(d=>d.key!=="both"):t,r=d=>Be(d.bed,this.hass,{...e,show_percentage_graphic:!0}).graphic;if(!(e.layout==="compact"?o.every(r):t.some(r)))return c;let l=i.some(d=>d.motors.some(h=>h.key==="lumbar"));return p`
      ${this._compactToggle("show_graphic_labels",!0)}
      ${this._compactToggle("show_percentage_graphic",!1)}
      ${l||e.show_lumbar_graphic?this._compactToggle("show_lumbar_graphic",!1):c}
    `}_graphicGroup(){let e=this._graphicOptions();return e===c?c:p`<div class="group">
      <div class="group-title">${_(this.hass,"editor.graphic_group")}</div>
      ${e}
    </div>`}render(){if(!this.hass||!this._config)return c;let e=this._bed();return p`
      ${this._editingDialog?p`<div class="group">
        <div class="group-title">${_(this.hass,"editor.dialog_configuration")}</div>
        <p class="hint">${_(this.hass,"editor.dialog_configuration_hint")}</p>
        <div class="recipes"><button @click=${()=>{this._editingDialog=!1}}>
          ${_(this.hass,"editor.back_to_compact")}
        </button></div>
      </div>`:c}
      <ha-form
        .hass=${this.hass}
        .data=${{device_id:this._config.device_id,name:this._config.name}}
        .schema=${this._deviceSchema()}
        .computeLabel=${this._computeLabel}
        @value-changed=${this._deviceChanged}
      ></ha-form>
      ${this._editingDialog?c:this._layoutGroup()}
      ${this._config.layout==="compact"?this._compactGroup():p`
        ${this._graphicGroup()}
        ${e?this._motorsGroup(e):c}
        ${e?this._sectionsGroup(e):c}
        ${e?this._memoryGroup(e):c}
      `}
    `}};le.styles=xe`
    select, input { min-width: 0; max-width: 60%; box-sizing: border-box;
      background: var(--card-background-color); color: var(--primary-text-color);
      border: 1px solid var(--divider-color); border-radius: 6px; padding: 8px; font: inherit; }
    .path-row { flex-wrap: wrap; }
    .path-row input { flex: 1; min-width: 180px; max-width: 100%; }
    .recipes { display: flex; gap: 6px; flex-wrap: wrap; }
    .recipes button { background: var(--secondary-background-color); color: var(--primary-text-color);
      border: 1px solid var(--divider-color); border-radius: 7px; min-height: 44px;
      padding: 8px 12px; cursor: pointer; font: inherit; font-size: .85rem; }
    .hint { color: var(--secondary-text-color); font-size: .8rem; line-height: 1.4; }
    button:focus-visible, select:focus-visible, input:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }

    .group {
      margin-top: 16px;
      border: 1px solid var(--divider-color);
      border-radius: 8px;
      padding: 8px 12px 12px;
    }
    .group-title {
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: var(--secondary-text-color);
      padding: 4px 0 8px;
    }
    .row {
      display: flex;
      align-items: center;
      gap: 10px;
      min-height: 40px;
    }
    .label,
    .row > ha-switch,
    .row > ha-checkbox {
      flex: 1;
      min-width: 0;
      color: var(--primary-text-color);
    }
    .reorder {
      display: inline-flex;
      gap: 2px;
    }
    .icon-btn {
      border: none;
      background: none;
      color: var(--secondary-text-color);
      cursor: pointer;
      width: 28px;
      height: 28px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      border-radius: 4px;
    }
    .icon-btn svg {
      width: 20px;
      height: 20px;
      fill: currentColor;
    }
    .icon-btn:hover:not([disabled]) {
      color: var(--primary-color);
      background: var(--secondary-background-color);
    }
    .icon-btn[disabled] {
      opacity: 0.3;
      cursor: default;
    }
    .sub {
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px solid var(--divider-color);
    }
    .sub-label {
      font-size: 0.8rem;
      color: var(--secondary-text-color);
      padding-bottom: 4px;
    }
  `,A([ge({attribute:!1})],le.prototype,"hass",2),A([P()],le.prototype,"_rootConfig",2),A([P()],le.prototype,"_editingDialog",2);Ve("adjustable-bed-card-editor",le);var B={PAUSE:1,VOLUME_SET:4,PREVIOUS_TRACK:16,NEXT_TRACK:32,TURN_ON:128,TURN_OFF:256,VOLUME_STEP:1024,PLAY:16384},hs=new Set(["back","legs","head","feet"]),R=class extends z{constructor(){super(...arguments);this._activePairedPane="both";this._synchronizationFailed=!1;this._tapRevision=0;this._detailsOpen=!1;this._watched=[];this._awaitingState=[];this._compactStopTargets=new Map;this._hold=new ze({pulse:(e,t)=>ot(this.hass,e,t),lease:(e,t,i,o)=>{let r=zt(this.hass,e,t,i);return r&&o&&O(e,t)&&this._retireCompactTargets(e,t),r},releaseLease:(e,t,i,o)=>{Nt(this.hass,e,t,i,o)},cancelHold:e=>this._call("adjustable_bed","cancel_hold",e),stopCover:(e,t)=>this._stopCompactTarget(e,t??e),stopBed:e=>{e&&this._stopCompactTarget(e)},changed:()=>{this._tapRevision++}});this._focusLossCleanup=null;this._windowPointerEnd=e=>{this._hold.endActiveFromPointer(e.pointerId,e.type==="pointercancel"||e.button===0,e.type==="pointercancel")};this._windowKeyUp=e=>{(e.key==="Enter"||e.key===" ")&&this._hold.endKeyboard(void 0,void 0,e.key)};this._navigate=()=>{let e=st(this._config?.navigation_path);e&&(this._hold.abandon(),history.pushState(null,"",e),window.dispatchEvent(new CustomEvent("location-changed",{detail:{replace:!1}})))};this._openDetails=async()=>{if(!this._config?.open_dialog){this._navigate();return}this._hold.abandon(),this._detailsCard||(this._detailsCard=document.createElement(this.localName),this._detailsCard.setConfig(it({...this._config,default_target:this._activePairedPane}))),this._detailsCard.hass=this.hass,this._detailsOpen=!0,await this.updateComplete;let e=this.renderRoot.querySelector(".bed-details-dialog");e&&!e.open&&e.showModal()};this._closeDetails=()=>{if(!this._detailsOpen&&!this._detailsCard)return;let e=this.renderRoot.querySelector(".bed-details-dialog");e?.open&&e.close(),this._detailsCard?._resetPositionActions(),this._detailsOpen=!1,this._detailsCard=void 0};this._detailsBackdrop=e=>{if(e.target!==e.currentTarget)return;let t=e.currentTarget.getBoundingClientRect();(e.clientX<t.left||e.clientX>t.right||e.clientY<t.top||e.clientY>t.bottom)&&this._closeDetails()};this._openSettings=()=>{this._hold.abandon(),history.pushState(null,"","/config/integrations/integration/adjustable_bed"),window.dispatchEvent(new CustomEvent("location-changed",{detail:{replace:!1}}))};this._closeEstimateDialog=()=>{let e=this.renderRoot?.querySelector?.("dialog.estimate-dialog");e?.open&&e.close();let t=this._estimateDialog;t?.kind==="reference"&&t.phase==="lowering"&&this._stopEstimate(t.ctx),this._estimateDialog=void 0}}set hass(e){this._hass=e,this._detailsCard&&(this._detailsCard.hass=e)}get hass(){return this._hass}connectedCallback(){super.connectedCallback(),this._removeHoldLifecycle=It(this._hold,document,window),window.addEventListener("pointerup",this._windowPointerEnd),window.addEventListener("pointercancel",this._windowPointerEnd),window.addEventListener("keyup",this._windowKeyUp),this._focusLossCleanup=Kt(window,document,()=>document.visibilityState==="hidden",()=>this._hold.releaseOnFocusLoss())}static async getConfigElement(){return document.createElement("adjustable-bed-card-editor")}static getStubConfig(e){return{type:"custom:adjustable-bed-card",device_id:e?Object.values(e.entities).find(i=>i.platform===j)?.device_id:void 0}}setConfig(e){if(!e)throw new Error("Invalid configuration");this._detailsOpen&&this._closeDetails(),this._config&&(this._hold.abandon(),this._compactStopTargets.size>0&&this._stopCompact(),this._resetPositionActions()),(e.device_id!==this._config?.device_id||e.default_target!==this._config?.default_target)&&(this._activePairedPane=e.default_target??"both"),this._config=e}getCardSize(){if(this._config?.layout!=="compact")return this._fullCardSize();let e=this._config;return Math.ceil((24+(e.show_header!==!1?36:0)+(e.show_graphic!==!1?150:0)+(e.compact_labels!=="none"?40:0)+(e.compact_actions?.length===0?0:110)+(e.show_motors===!0?180:0)+(e.show_lighting===!0?70:0)+(e.show_connection===!0?50:0))/50)}_fullCardSize(){let e=this._config,t=this.hass;if(!e||!t)return 8;let i=V(t,e.device_id).map(r=>r.bed),o=r=>K.filter(a=>e[`show_${a}`]!==!1&&Be(r,t,e)[a]).reduce((a,l)=>a+(l==="graphic"?3:l==="motors"?1+r.motors.length:2),0);return(i.length>1?2:1)+Math.max(0,...i.map(o))}getGridOptions(){return{columns:this._config?.layout==="compact"?6:12,min_columns:6,rows:"auto"}}disconnectedCallback(){window.removeEventListener("pointerup",this._windowPointerEnd),window.removeEventListener("pointercancel",this._windowPointerEnd),window.removeEventListener("keyup",this._windowKeyUp),this._focusLossCleanup?.(),this._focusLossCleanup=null,this._removeHoldLifecycle?.(),this._removeHoldLifecycle=void 0,super.disconnectedCallback(),this._hold.abandon(),this._resetPositionActions(),this._closeDetails()}shouldUpdate(e){if(e.has("_config")||e.has("_detailsOpen")||e.has("_saveModeFor")||e.has("_activePairedPane")||e.has("_synchronizingTo")||e.has("_synchronizationFailed")||e.has("_estimateDialog")||e.has("_savedEditFor")||e.has("_tapRevision")||!e.has("hass")||!this.hass)return!0;let t=e.get("hass");if(!t||t.entities!==this.hass.entities||t.devices!==this.hass.devices||t.formatEntityName!==this.hass.formatEntityName)return!0;for(let i of[...this._watched,...this._awaitingState])if(t.states[i]!==this.hass.states[i])return!0;return!1}render(){if(!this.hass||!this._config)return c;if(!this._config.device_id)return this._notice("card.no_device");let e=this.hass.devices??{};if(Object.keys(e).length>0&&!e[this._config.device_id])return this._notice("card.device_missing");let t=this.hass.states;this._awaitingState=Object.values(this.hass.entities).filter(d=>d.platform===j&&!t[d.entity_id]).map(d=>d.entity_id);let i=be(this.hass,this._config.device_id),o=ce(this.hass,i);if(i&&o.length)return this._renderPaired(i,o);if(this._config.device_id&&Ue(this.hass,this._config.device_id))return this._renderSingleAddressPaired(this._config.device_id);let r=H(this.hass,this._config.device_id);if(this._watched=this._collectWatched(r),X(r))return this._notice("card.no_entities");if(this._config.layout==="compact")return this._renderCompact(this._config.device_id,[{key:"both",label:this._title(),bed:r}],!1);let a=this._config.device_id;this._scopePositionActions(a);let l={deviceId:a,paired:!1,sides:[{key:"bed",deviceId:a,label:this._title(),motors:r.motors}],savedPositions:r.savedPositions};return p`
      <ha-card>
        ${this._header(r)}
        ${this._renderSections(r,"theme",void 0,void 0,void 0,l)}
        ${this._estimateDialogTemplate()}
      </ha-card>
    `}_renderSections(e,t="theme",i,o,r,a){let l=this._config,d={graphic:()=>l.show_graphic!==!1?i??this._graphic(e,t):c,motors:()=>l.show_motors!==!1?this._motors(e,o,r,a):c,firmness:()=>l.show_firmness!==!1?this._firmness(e):c,presets:()=>l.show_presets!==!1?this._presets(e):c,saved_positions:()=>l.show_saved_positions!==!1&&a?this._savedPositions(a):c,memory:()=>l.show_memory!==!1?this._memory(e):c,lighting:()=>l.show_lighting!==!1?this._lighting(e):c,massage:()=>l.show_massage!==!1?this._massage(e):c,audio:()=>l.show_audio!==!1?this._audio(e):c,utility:()=>l.show_utility!==!1?this._utility(e):c,climate:()=>l.show_climate!==!1?this._climate(e):c,connection:()=>l.show_connection!==!1?this._connection(e):c};return this._orderedSections().map(h=>d[h]?.()??c)}_renderPaired(e,t){let i=this.hass,o=H(i,e),r=t.map((u,y)=>({key:u,label:G(i,u)??u,shortLabel:Vt(G(i,u)??u,G(i,e)),bed:H(i,u),graphicTone:y===0?"left":"right",synchronizationTarget:{deviceId:u}}));de(o,r.map(u=>u.bed));let a=r.flatMap(u=>u.bed.stop?[u.bed.stop]:[]),l=o.stop,d=[...new Set([...l?[l]:[],...a])],h=r.map((u,y)=>({key:this._estimateSideKey(u.bed,y),deviceId:u.key,label:u.label,motors:u.bed.motors})),g=[{key:"both",label:_(i,"card.both_sides"),bed:o,stopScope:d,remainingStopIds:a,estimate:{deviceId:e,side:"both",paired:!0,sides:h,savedPositions:o.savedPositions,matchSides:o.matchSides}},...r.map((u,y)=>({...u,stopScope:u.bed.stop?[u.bed.stop]:[],estimate:{deviceId:u.key,paired:!0,sides:[h[y]],savedPositions:o.savedPositions}}))];return this._watched=[o,...r.map(u=>u.bed)].flatMap(u=>this._collectWatched(u)),X(o)&&r.every(u=>X(u.bed))?this._notice("card.no_entities"):this._renderPairedCard(e,g)}_renderSingleAddressPaired(e){let t=this.hass,i={both:H(t,e,"both"),left:H(t,e,"left"),right:H(t,e,"right")};de(i.both,[i.left,i.right]);let o=[i.left.stop,i.right.stop].filter(r=>r!==void 0);return this._watched=Object.values(i).flatMap(r=>this._collectWatched(r)),Object.values(i).every(r=>X(r))?this._notice("card.no_entities"):this._renderPairedCard(e,[{key:"both",label:_(t,"card.both_sides"),bed:i.both,stopScope:[...new Set([i.both.stop,...o].filter(r=>r!==void 0))],remainingStopIds:o},{key:"left",label:_(t,"card.left_side"),bed:i.left,graphicTone:"left",stopScope:i.left.stop?[i.left.stop]:[],synchronizationTarget:{deviceId:e,side:"left"}},{key:"right",label:_(t,"card.right_side"),bed:i.right,graphicTone:"right",stopScope:i.right.stop?[i.right.stop]:[],synchronizationTarget:{deviceId:e,side:"right"}}])}_renderPairedCard(e,t){if(this._config?.layout==="compact")return this._renderCompact(e,t,!0);let i=t.filter(l=>!X(l.bed)),o=i.find(l=>l.key===this._activePairedPane)??i[0];this._scopePositionActions(e,o.key,t);let r=i.filter(l=>l.key!=="both"),a=o.key==="both";return p`
      <ha-card class="paired-card">
        ${this._header(o.bed,e)}
        <div
          class="pane-tabs"
          role="tablist"
          style=${`--pane-count:${i.length}`}
          @keydown=${l=>this._paneTabKey(l,i,o.key)}
        >
          ${i.map((l,d)=>p`
              <button
                class="pane-tab side-${l.graphicTone??"theme"} ${l.key===o.key?"active":""}"
                role="tab"
                id=${`pane-tab-${d}`}
                aria-controls="pane-panel"
                aria-selected=${l.key===o.key?"true":"false"}
                aria-label=${l.label}
                tabindex=${l.key===o.key?"0":"-1"}
                @click=${()=>this._selectPairedPane(l.key)}
              >
                ${l.graphicTone?p`<span class="dual-swatch" aria-hidden="true"></span>`:c}
                <span>${this._paneTabLabel(l)}</span>
              </button>
            `)}
        </div>
        <div class="pane" role="tabpanel" id="pane-panel"
          aria-labelledby=${`pane-tab-${i.indexOf(o)}`}>
          ${this._renderSections(o.bed,o.graphicTone,a?this._pairedOverview(r):void 0,o.stopScope,o.remainingStopIds,o.estimate)}
          ${a&&this._config?.show_lighting!==!1?this._combinedLighting(o.bed,r):c}
          ${a&&this._config?.show_connection!==!1?this._combinedBluetooth(r):c}
        </div>
        ${this._estimateDialogTemplate()}
      </ha-card>
    `}_paneTabLabel(e){return e.key==="both"?_(this.hass,"card.both"):e.shortLabel??e.label}_paneTabKey(e,t,i){let o=t.findIndex(d=>d.key===i),r=getComputedStyle(this).direction==="rtl",a={ArrowRight:r?-1:1,ArrowLeft:r?1:-1}[e.key],l=a!==void 0?(o+a+t.length)%t.length:e.key==="Home"?0:e.key==="End"?t.length-1:void 0;l!==void 0&&(e.preventDefault(),this._selectPairedPane(t[l].key),this.updateComplete.then(()=>this.renderRoot.querySelector(`#pane-tab-${l}`)?.focus()))}_renderCompact(e,t,i){let o=this._config,r=t.find(b=>b.key===this._activePairedPane);this._scopePositionActions(e,r?.key,t);let a=r?.bed,l=a?fe(this.hass,a,o.compact_actions):[],d=o.show_motors===!0&&a?a.motors.filter(b=>b.cover||b.up||b.down||b.position):[],h=l.length>0||d.length>0||o.show_lighting===!0,g=o.compact_actions?.length!==0||o.show_motors===!0||o.show_lighting===!0,u=i?t.filter(b=>b.key!=="both"):t,y=!!a&&Le(a).length>0,f=l.length>0||d.length>0,x=o.open_dialog||st(o.navigation_path);return p`
      <ha-card class="compact-card ${g?"":"compact-glance"} ${o.animate===!1?"no-animation":""}">
        ${o.show_header!==!1?p`
          <div class="compact-header">
            <span class="title">${this._title(e)}</span>
            ${x?p`<button class="compact-open" @click=${this._openDetails}
              aria-label=${_(this.hass,"compact.open")}>
              <ha-icon icon="mdi:open-in-new"></ha-icon>
            </button>`:c}
          </div>`:c}
        ${i&&g?o.show_side_selector!==!1?p`
          <div class="pane-tabs compact-tabs" role="group"
            style=${`--pane-count:${t.filter(b=>!X(b.bed)).length}`}
            aria-label=${_(this.hass,"compact.target")}>
            ${t.filter(b=>!X(b.bed)).map(b=>p`
              <button class="pane-tab side-${b.graphicTone??"theme"} ${b.key===r?.key?"active":""}"
                aria-pressed=${b.key===r?.key?"true":"false"}
                aria-label=${b.label}
                title=${b.label}
                @click=${()=>this._selectPairedPane(b.key)}>
                ${b.graphicTone?p`<span class="dual-swatch" aria-hidden="true"></span>`:c}
                <span class="compact-tab-label">${this._paneTabLabel(b)}</span>
              </button>`)}
          </div>`:p`<div class="compact-target">
            ${r?_(this.hass,"compact.target_fixed",{side:r.label}):_(this.hass,"compact.target_missing")}
          </div>`:c}
        ${o.show_graphic!==!1?this._compactGraphic(u):c}
        ${this._compactReadouts(u)}
        ${!r&&g?p`<div class="hint" role="status">
          ${_(this.hass,"compact.target_missing")}</div>`:c}
        ${d.length?p`<div class="rows compact-motors">
          ${d.map(b=>b.cover||b.up||b.down?this._motorRow(b,a?.stop,!0,r?.stopScope,r?.remainingStopIds):this._moreInfoRow(b.position))}
        </div>`:c}
        ${l.length||f||this._compactStopTargets.size?p`
          <div class="tiles compact-actions">
            ${l.map(({entityId:b})=>p`<button class="tile"
              ?disabled=${!y||!this._available(b)}
              @click=${()=>this._compactRecall(b,a)}>
              ${this._icon(b)}<span class="tile-label">${S(this.hass,b)}</span>
            </button>`)}
            <button class="tile compact-stop"
              ?disabled=${!y&&this._compactStopTargets.size===0}
              @click=${()=>this._stopCompact(a)}>
              <ha-icon icon="mdi:stop"></ha-icon>
              <span class="tile-label">${_(this.hass,"action.stop")}</span>
            </button>
          </div>`:c}
        ${o.show_lighting===!0&&a?p`
          ${this._lighting(a)}
          ${i&&r?.key==="both"?this._combinedLighting(a,u):c}
        `:c}
        ${o.show_connection===!0?i&&r?.key==="both"?this._combinedBluetooth(u):p`<div class="compact-connections">
          ${u.map(b=>{let $=this._connectionStatus(b.bed);return $?p`<span>${this._connectionDot(b.bed)}
              ${b.label}: ${_(this.hass,`status.${$}`)}</span>`:c})}
        </div>`:c}
        ${!h&&o.show_graphic===!1&&o.compact_labels==="none"&&o.show_header===!1&&o.show_connection!==!0?p`<div class="hint">${this._title(e)}</div>`:c}
        ${this._estimateDialogTemplate()}
      </ha-card>
      ${this._detailsOpen?p`<dialog class="bed-details-dialog" aria-label=${this._title(e)}
        @close=${this._closeDetails} @click=${this._detailsBackdrop}>
        <div class="bed-details-heading">
          <strong>${this._title(e)}</strong>
          <button class="bed-details-close" @click=${this._closeDetails}
            aria-label=${_(this.hass,"action.close")}>✕</button>
        </div>
        <div class="bed-details-content">${this._detailsCard}</div>
      </dialog>`:c}`}_compactGraphic(e){let t=e.map(g=>this._graphicState(g.bed)),i=t[0],o=t[1],r=t.length>0&&t.every(g=>g!==void 0),a=e.map((g,u)=>`${g.label}: ${t[u]?this._positionSummary(t[u]):_(this.hass,"compact.no_position")}`).join(". "),l=r&&i?o?wt({left:i,right:o}):yt({...i,upper:{...i.upper,label:i.middle?i.upper.label:void 0},lower:{...i.lower,label:i.middle?i.lower.label:void 0}}):p`<div class="compact-no-position"><ha-icon icon="mdi:bed-outline"></ha-icon>
          <span>${_(this.hass,"compact.no_position")}</span></div>`,d=this._config?.show_percentage_graphic===!0&&r&&t.some(g=>g?.estimated)?$t(e.flatMap(g=>me(this.hass,g.bed.motors))):void 0,h=p`${l}${d?p`<span class="estimate-chip chip-${d}
      compact-estimate-chip">${this._t(`estimate.chip_${d}`)}</span>`:c}`;return this._config?.open_dialog||st(this._config?.navigation_path)?p`<button class="compact-graphic" @click=${this._openDetails}
          aria-label="${_(this.hass,"compact.open")}. ${a}">${h}</button>`:p`<div class="compact-graphic" role="img" aria-label=${a}>${h}</div>`}_compactReadouts(e){let t=this._config?.compact_labels??"angles";return t==="none"?c:p`<div class="compact-readouts ${t==="names"?"compact-names":""}">
      ${e.map(i=>p`<div class="side-${i.graphicTone??"theme"}">
        <span class="compact-side-name" title=${i.label}>
          <span class="dual-swatch" aria-hidden="true"></span>
          <span class="compact-side-label" aria-hidden="true">${i.shortLabel??i.label}</span>
          <span class="visually-hidden">${i.label}</span>
        </span>
        ${t==="angles"?p`<span class="compact-position"
          title=${Qe(i.bed.motors,this._config?.show_lumbar_graphic===!0).map(o=>`${this._motorName(o)} ${this._compactReadout(o)??"?"}`).join(" \xB7 ")}
        >${Qe(i.bed.motors,this._config?.show_lumbar_graphic===!0).filter(o=>o.angle||o.position||o.cover||o.estimate).map(o=>this._compactReadout(o)??"?").join(" / ")||_(this.hass,"compact.no_position")}</span>`:c}
      </div>`)}
    </div>`}_compactReadout(e){return e.angle||e.position||!e.estimate?this._readout(e):Et(Pe(this.hass,e),!0,(t,i)=>this._t(t,i))?.readout??"?"}_available(e){let t=this._state(e)?.state;return t!==void 0&&t!=="unavailable"}_compactRecall(e,t){this._hold.abandon(),Le(t).forEach(i=>this._retainCompactTarget(i)),this._press(e),this.requestUpdate()}_stopCompact(e){let t=[...new Set([...e?Le(e):[],...this._compactStopTargets.keys()])];this._hold.cancelForStopScope(t);for(let i of t)this._compactStopTargets.has(i)||this._retainCompactTarget(i);for(let i of this._compactStopTargets.keys())this._stopCompactTarget(i,i,e!==void 0);this._compactStopTargets.size&&this.requestUpdate()}_stopCompactTarget(e,t=e,i=!1){let o=this._compactStopTargets.get(t),r=this.hass;if(!r||o?.pending&&!i)return;o&&o.pending++;let a=e.startsWith("cover.");r.callService(a?"cover":"button",a?"stop_cover":"press",{entity_id:e}).then(()=>{o!==void 0&&this._compactStopTargets.get(t)===o&&(this._compactStopTargets.delete(t),this.requestUpdate())}).catch(()=>{}).finally(()=>{o&&o.pending--})}_retainCompactTarget(e){this._compactStopTargets.set(e,{target:F(this.hass,e),pending:0})}_selectPairedPane(e){this._activePairedPane!==e&&(this._hold.endTap(),this._activePairedPane=e,this._resetPositionActions(),this._synchronizationFailed=!1)}_scopePositionActions(e,t,i){let o=i?.map(d=>d.key).sort()??[],r=rt(this.hass,[e,...o]);for(let[,d]of r)this._watched.includes(d)||this._watched.push(d);let a=JSON.stringify([e,t,o,r]),l=this._estimateDialog;(a!==this._positionScope||l?.kind==="confirm"&&(!this._watched.includes(l.entityId)||this._actionTarget(l.entityId)!==l.target))&&(this._positionScope=a,this._resetPositionActions())}_resetPositionActions(){this._saveModeFor=void 0,this._savedEditFor=void 0,this._estimateDialog&&this._closeEstimateDialog()}_actionAssignment(e){let t=this.hass?.entities[e],i=this.hass?.states[e]?.attributes;return JSON.stringify([t?.device_id,!!t?.hidden,i?.bed_side??i?.side,i?.card_role,i?.card_slot,i?.requires_confirmation])}_actionTarget(e){let t=this._config?.device_id,i=this.hass,o=i&&be(i,t),r=i?ce(i,o).sort():[];return JSON.stringify([this._actionAssignment(e),t,o,!!(t&&i?.devices?.[t]),r,i&&o&&rt(i,[o,...r])])}_connectionStatus(e){if(!e.connectivity)return;let t=this._state(e.connectivity);return t?.attributes?.state_detail==="connecting"?"connecting":t?.state==="on"?"connected":t?.attributes?.state_detail==="idle"?"idle":"disconnected"}_connectionDot(e){let t=this._connectionStatus(e);return t?p`<span
      class="connection-dot ${t}"
      title=${_(this.hass,`status.${t}`)}
    ></span>`:c}_pairedOverview(e){let t=e.map(r=>({pane:r,graphic:this._graphicState(r.bed)})).filter(r=>r.graphic!==void 0);if(t.length<2)return c;let[i,o]=t;return p`
      <div class="graphic dual-graphic">
        ${wt({left:i.graphic,right:o.graphic})}
      </div>
      <div class="dual-readouts">
        ${[i,o].map(({pane:r,graphic:a},l)=>p`
            <div class="dual-readout side-${l===0?"left":"right"}">
              <span class="dual-side-name">
                <span class="dual-swatch"></span>${r.label}
              </span>
              <span class="dual-position">
                ${this._positionSummary(a)}
              </span>
            </div>
          `)}
      </div>
      ${this._synchronizeSelector(i.pane,o.pane)}
    `}_synchronizeSelector(e,t){if(!e.synchronizationTarget||!t.synchronizationTarget)return c;let i=this._synchronizationPlan(e.bed,t.bed),o=this._synchronizationPlan(t.bed,e.bed);if(i.length===0&&o.length===0)return c;let r=this._synchronizingTo!==void 0;return p`
      <div class="dual-sync-row">
        <ha-icon icon="mdi:sync"></ha-icon>
        <span class="dual-sync-label">${_(this.hass,"sync.label")}</span>
        <div class="dual-sync-actions">
          <button
            class="dual-sync-btn side-left ${this._synchronizingTo==="left"?"is-active":""}"
            aria-label="${_(this.hass,"sync.label")} ${e.label}"
            aria-busy=${this._synchronizingTo==="left"?"true":"false"}
            ?disabled=${r||i.length===0}
            @click=${()=>void this._synchronizePositions(e,t,"left")}
          >
            ${this._synchronizingTo==="left"?p`<ha-icon class="dual-sync-spinner" icon="mdi:loading"></ha-icon>`:p`<span class="dual-swatch"></span>`}
            <span>${e.label}</span>
          </button>
          <button
            class="dual-sync-btn side-right ${this._synchronizingTo==="right"?"is-active":""}"
            aria-label="${_(this.hass,"sync.label")} ${t.label}"
            aria-busy=${this._synchronizingTo==="right"?"true":"false"}
            ?disabled=${r||o.length===0}
            @click=${()=>void this._synchronizePositions(e,t,"right")}
          >
            ${this._synchronizingTo==="right"?p`<ha-icon class="dual-sync-spinner" icon="mdi:loading"></ha-icon>`:p`<span class="dual-swatch"></span>`}
            <span>${t.label}</span>
          </button>
        </div>
      </div>
      ${this._synchronizationFailed?p`<div class="dual-sync-error" role="status">
            <ha-icon icon="mdi:alert-circle-outline"></ha-icon>
            <span>${_(this.hass,"sync.incomplete")}</span>
          </div>`:c}
    `}_synchronizationPlan(e,t){let i=new Map(t.motors.map(a=>[a.key,a])),o=e.motors.filter(a=>hs.has(a.key)&&i.has(a.key)&&this._hasPositionFeedback(a)&&this._hasPositionFeedback(i.get(a.key)));if(o.length===0)return[];let r=o.map(a=>({motor:a.key,position:this._angle(a)}));return r.some(a=>a.position===void 0)||o.some(a=>this._angle(i.get(a.key))===void 0)?[]:r}_hasPositionFeedback(e){return e.angle!==void 0||e.position!==void 0}async _synchronizePositions(e,t,i){if(this._synchronizingTo||!this.hass)return;let o=i==="left"?e:t,r=i==="left"?t:e,a=r.synchronizationTarget;if(!a)return;let l=this._synchronizationPlan(o.bed,r.bed);if(l.length!==0){this._synchronizingTo=i,this._synchronizationFailed=!1;try{await this.hass.callService(j,"set_positions",{device_id:[a.deviceId],positions:l,...a.side?{side:a.side}:{}})}catch{this._synchronizationFailed=!0}finally{this._synchronizingTo=void 0}}}_positionSummary(e){return(e.upperMotor===e.lowerMotor?[e.upperMotor]:[e.upperMotor,...e.middleMotor?[e.middleMotor]:[],e.lowerMotor]).map(i=>{let o=this._readout(i);return o?`${this._motorName(i)} ${o}`:this._motorName(i)}).join(" \xB7 ")}_combinedLighting(e,t){if(this._hasLighting(e))return c;if(t.some(({bed:g})=>this._usesLightToggleFallback(g)))return c;let i=t.map(g=>this._mainLight(g.bed)).filter(g=>g!==void 0);if(i.length===0)return c;let o=i.filter(g=>this._state(g)?.state==="on").length,r=o===i.length,a=o>0,l=r?"combined.on":a?"combined.mixed":"combined.off",d=_(this.hass,"combined.lights");if(i.some(g=>{let u=this._state(g);return u?.attributes.assumed_state===!0||u?.state!=="on"&&u?.state!=="off"})){let g=this._t("action.off"),u=this._t("action.on");return p`
        ${this._heading("section.lighting")}
        <div class="entity-row combined-entity-row" role="group" aria-label=${d}>
          <ha-icon class="icon" icon="mdi:lightbulb-group-outline"></ha-icon>
          <div class="entity-row-text">
            <span>${d}</span>
          </div>
          <button class="dialog-btn" aria-label=${`${d}: ${g}`}
            @click=${()=>this._setEntities(i,!1)}>${g}</button>
          <button class="dialog-btn" aria-label=${`${d}: ${u}`}
            @click=${()=>this._setEntities(i,!0)}>${u}</button>
        </div>
      `}return p`
      ${this._heading("section.lighting")}
      <div class="entity-row combined-entity-row">
        <ha-icon
          class="icon ${a?"active":""}"
          icon="mdi:lightbulb-group-outline"
        ></ha-icon>
        <div class="entity-row-text">
          <span>${d}</span>
          <span class="secondary">${_(this.hass,l)}</span>
        </div>
        <button
          class="toggle ${a?"on":""} ${a&&!r?"mixed":""}"
          role="switch"
          aria-label=${d}
          aria-checked=${r?"true":"false"}
          @click=${()=>this._setEntities(i,!r)}
        >
          <span class="knob"></span>
        </button>
      </div>
    `}_combinedBluetooth(e){let t=e.filter(i=>i.bed.connectivity).map(i=>({pane:i,entityId:i.bed.connectivity}));return t.length===0?c:p`
      ${this._heading("section.bluetooth")}
      <div class="bluetooth-grid">
        ${t.map(({pane:i,entityId:o})=>{let r=this._connectionStatus(i.bed),l=this._state(o)?.attributes.rssi;return p`
            <div class="bluetooth-receiver" role="group" aria-label=${i.label}>
            <button
              class="bluetooth-status ${r}"
              @click=${()=>this._moreInfo(o)}
            >
              <ha-icon
                icon=${r==="connected"?"mdi:bluetooth-connect":r==="connecting"?"mdi:bluetooth-transfer":r==="idle"?"mdi:bluetooth":"mdi:bluetooth-off"}
              ></ha-icon>
              <span class="bluetooth-copy">
                <span>${i.label}</span>
                <span class="bluetooth-detail">
                  ${_(this.hass,`status.${r}`)}${typeof l=="number"?` \xB7 ${l} dBm`:""}
                </span>
              </span>
            </button>
            <div class="tiles">
              ${i.bed.connect?this._tile(i.bed.connect,()=>this._press(i.bed.connect),{icon:"mdi:bluetooth-connect",cls:"success"}):c}
              ${i.bed.disconnect?this._tile(i.bed.disconnect,()=>this._press(i.bed.disconnect),{icon:"mdi:bluetooth-off"}):c}
            </div>
            </div>
          `})}
      </div>
    `}_mainLight(e){return e.lights.light??e.lights.switch}_usesLightToggleFallback(e){let t=e.lights.toggle,i=this._mainLight(e);if(!i||!t||this._state(t)?.attributes.light_toggle_fallback!==!0)return!1;let o=this._state(i)?.state;return o!=="on"&&o!=="off"}_hasLighting(e){return we(e.lights)}_orderedSections(){let e=this._config?.section_order;if(!e?.length)return[...K];let t=new Set(K),i=e.filter(r=>t.has(r)),o=K.filter(r=>!i.includes(r));return[...i,...o]}_header(e,t){let i=this._connectionStatus(e),o={connected:{cls:"ok",icon:"mdi:bluetooth-connect",key:"status.connected"},connecting:{cls:"connecting",icon:"mdi:bluetooth-transfer",key:"status.connecting"},idle:{cls:"idle",icon:"mdi:bluetooth",key:"status.idle"},disconnected:{cls:"off",icon:"mdi:bluetooth-off",key:"status.disconnected"}};return p`
      <div class="header">
        <ha-icon class="header-icon" icon="mdi:bed-king-outline"></ha-icon>
        <span class="title">${this._title(t)}</span>
        ${i===void 0?c:p`
                <button
                  class="conn ${o[i].cls}"
                  @click=${()=>this._moreInfo(e.connectivity)}
                  title=${_(this.hass,o[i].key)}
                  aria-label=${_(this.hass,o[i].key)}
                >
                  <ha-icon icon=${o[i].icon}></ha-icon>
                </button>
              `}
      </div>
    `}_graphic(e,t="theme"){let i=this._graphicState(e);return i?p`
      <div class="graphic">
        ${yt(i,t)}
      </div>
    `:c}_graphicState(e){let t=this.hass;if(!t)return;let i=this._config?.show_percentage_graphic===!0,o=e.motors.filter(b=>{let $=b.angle??b.position,C=this._state($??"")?.attributes.unit_of_measurement;return C==="\xB0"||i&&C==="%"}),r=o.length===0,a=b=>r?Et(Pe(t,b),i,($,C)=>this._t($,C)):Ci(b,t,i),l=He(r?e.motors.filter(b=>a(b)!==void 0):o);if(!l)return;let{upper:d,lower:h}=l,g=this._config?.show_lumbar_graphic===!0,u=g?e.motors.find(b=>b.key==="lumbar"):void 0,y=a(d),f=a(h);if(!y||!f)return;let x=!r&&e.motors.some(b=>{let $=b.cover?this._state(b.cover)?.state:void 0;return $==="opening"||$==="closing"});return{upperMotor:d,showLabels:this._config?.show_graphic_labels!==!1,stackLabels:i||g,lowerMotor:h,middleMotor:u,upper:{label:this._motorName(d),...y},lower:{label:this._motorName(h),...f},middle:u?{label:this._motorName(u),...a(u)}:void 0,moving:x,...r?{estimated:!0}:{}}}_motors(e,t,i,o){let r=t??(e.stop?[e.stop]:[]);if(!Tt(e))return c;let a=e.stop&&Ge(this.hass,e.stop),l=Qe(e.motors,this._config?.show_lumbar_graphic===!0).filter(et),d=St(e),h=l.length>0||d.length>0||!!e.synchro||!!e.controlSide||!!e.motorExtras?.length,g=o?this._contextEstimates(o):[];return p`
      ${o&&g.length?this._estimateAlertTemplate(o,g):c}
      ${h?this._positionHeading(g):c}
      ${o?.side==="both"?this._estimateOverview(o):c}
      ${e.controlSide?this._moreInfoRow(e.controlSide):c}
      ${e.synchro?this._toggleRow(e.synchro):c}
      ${e.motorExtras?.map(u=>u.startsWith("switch.")?this._switchRow(u):this._moreInfoRow(u))}
      ${l.length?p`<div class="rows">
              ${l.map(u=>this._motorRow(u,e.stop,!1,r,i))}
            </div>`:c}
      ${d.length?p`<div class="rows">
              ${d.map(u=>this._moreInfoRow(u.position))}
            </div>`:c}
      ${e.stop&&a&&a.heldControl?.tapBeforeHold?this._heldActionTile(e.stop,a,e.stop,void 0,r):e.stop?p`<button class="stop-all" @click=${()=>ie(this._hold,e.stop,r,void 0,this.hass)} ?data-armed=${this._hold.tapMoving}>
              <ha-icon icon="mdi:stop"></ha-icon>
              <span>${_(this.hass,"action.stop_all")}</span>
            </button>`:c}
      ${e.extraStops?.map(u=>p`<button class="stop-all" @click=${()=>ie(this._hold,u,[...r,u],void 0,this.hass)} ?data-armed=${this._hold.tapMoving}>
        <ha-icon icon="mdi:stop"></ha-icon>
        <span>${S(this.hass,u)}</span>
      </button>`)}
    `}_firmness(e){return e.firmness.length===0?c:p`
      ${this._heading("section.firmness")}
      <div class="rows">${e.firmness.map(t=>this._moreInfoRow(t))}</div>
    `}_motorRow(e,t,i=!1,o,r){let a=this._hold.tapDirection(e),l=a?_(this.hass,`tap.moving_${a}`):this._readout(e),d=e.position??e.estimate,h=!!e.cover||!!t,g=p`
      <span>${this._motorName(e)}</span>
      ${l&&!i?p`<span class="readout ${a?"moving":""}">${l}</span>`:c}
    `;return p`
      <div class="row">
        ${d?p`<button
              class="row-label position-label"
              @click=${()=>this._moreInfo(d)}
            >${g}</button>`:p`<div class="row-label">${g}</div>`}
        <div class="control-group">
          ${i?this._motorDirection(e,"down",t,o,r):c}
          ${this._motorDirection(e,"up",t,o,r)}
          ${i?c:p`<button
            class="cg-btn"
            aria-label=${_(this.hass,"action.motor_stop",{motor:this._motorName(e)})}
            @click=${()=>this._motorStop(e,t,o)}
            ?disabled=${!h}
          >
            <ha-icon icon="mdi:stop"></ha-icon>
          </button>`}
          ${i?c:this._motorDirection(e,"down",t,o,r)}
        </div>
      </div>
    `}_motorDirection(e,t,i,o,r){let a=e.cover??e[t],l=!!e.cover||!!i,d=e.cover?this.hass?.states[e.cover]?.attributes.supported_features:void 0,g=typeof d=="number"&&(d&(t==="up"?1:2))===0,u=!a||g||!l&&!e.releaseButton||this._config?.layout==="compact"&&(!l||!this._available(a)),y=!e.cover&&!!a&&this.hass?.states[a]?.attributes.requires_confirmation===!0;if(a&&(e.singlePress||y))return p`
        <button class="cg-btn"
          aria-label=${_(this.hass,`action.motor_${t}`,{motor:this._motorName(e)})}
          @keydown=${f=>{f.repeat&&(f.key==="Enter"||f.key===" ")&&f.preventDefault()}}
          @click=${()=>{if(!e.cover)return this._press(a);this._markCompactTarget(e,i),this._cover(e.cover,t==="up"?"open_cover":"close_cover")}}
          ?disabled=${u}
        ><ha-icon icon=${`mdi:chevron-${t}`}></ha-icon></button>`;if(this._config?.tap_to_move===!0&&jt(e,t)){let f=this._hold.tapDirection(e)===t;return p`
        <button class="cg-btn tap ${f?"moving":""}"
          aria-label=${_(this.hass,`action.motor_${t}`,{motor:this._motorName(e)})}
          aria-pressed=${f?"true":"false"}
          @keydown=${x=>{x.repeat&&(x.key==="Enter"||x.key===" ")&&x.preventDefault()}}
          @click=${()=>this._tapMove(e,t,i,o,r)}
          ?disabled=${u&&!f}
        ><ha-icon icon=${`mdi:chevron-${t}`}></ha-icon></button>`}return p`
      <button class="cg-btn"
        aria-label=${_(this.hass,`action.motor_${t}`,{motor:this._motorName(e)})}
        @pointerdown=${f=>this._startHold(f,e,t,i,o,r)}
        @pointerup=${f=>this._endPointerHold(f,e,i)}
        @pointercancel=${f=>this._endPointerHold(f,e,i)}
        @keydown=${f=>this._startHold(f,e,t,i,o,r)}
        @keyup=${f=>this._endKeyHold(f,e,i)}
        @blur=${()=>this._hold.endKeyboard(e,i,void 0,!0)}
        @click=${f=>this._activateWithoutPointer(f,e,t,i,o)}
        ?disabled=${u}
      ><ha-icon icon=${`mdi:chevron-${t}`}></ha-icon></button>`}_presets(e){return Mt(e)?p`
      ${this._heading("section.presets")}
      <div class="tiles">
        ${e.presets.map(t=>this._actionTile(t,e.stop))}
        ${e.presetSaves.map(t=>this._actionTile(t))}
      </div>
    `:c}_utility(e){return Pt(e)?p`
      ${this._heading("section.utility")}
      <div class="tiles">
        ${e.utility.map(t=>this._actionTile(t,e.stop))}
      </div>
      ${e.utilitySwitches?.map(t=>this._switchRow(t))}
      ${e.utilitySelects?.map(t=>this._moreInfoRow(t))}
      ${e.utilityNumbers?.map(t=>this._moreInfoRow(t))}
      ${e.utilityStates?.map(t=>this._moreInfoRow(t))}
    `:c}_actionTile(e,t,i=()=>this._press(e)){let o=Ge(this.hass,e);return o?this._heldActionTile(e,o,t):this._tile(e,i)}_heldActionTile(e,t,i,o,r){let a=e===i,l=a?_(this.hass,"action.stop_all"):S(this.hass,e),d=a?p`<ha-icon icon="mdi:stop"></ha-icon><span>${l}</span>`:o?p`<ha-icon class="icon" icon=${o}></ha-icon>`:p`${this._icon(e)}<span class="tile-label">${l}</span>`;return p`<button class=${a?"stop-all held":o?"tile audio-button held":"tile held"}
      ?data-armed=${a&&this._hold.tapMoving}
      aria-label=${l} title=${o?l:c}
      @pointerdown=${h=>this._startHold(h,t,"up",i,r)}
      @pointerup=${h=>this._endPointerHold(h,t,i)}
      @pointercancel=${h=>this._endPointerHold(h,t,i)}
      @keydown=${h=>this._startHold(h,t,"up",i,r)}
      @keyup=${h=>this._endKeyHold(h,t,i)}
      @blur=${()=>this._endHold(t,i,!0)}
      @click=${h=>this._activateWithoutPointer(h,t,"up",i,r)}
      ?disabled=${!(i||t.releaseButton||O(t,"up"))||!this._available(e)}>
      ${d}
    </button>`}_memory(e){let t=e.memory,i=this._config?.memory_slots;if(i&&i.length){let l=new Set(i.map(Number));t=t.filter(d=>l.has(d.slot))}let o=this._config?.memory_save!==!1&&t.some(l=>l.save),r=JSON.stringify(t.map(({slot:l,goto:d,save:h})=>[l,d,h,h&&this._actionAssignment(h)]));if(this._saveModeFor&&(!o||this._saveModeFor!==r)&&(this._saveModeFor=void 0),t.length===0)return c;let a=this._saveModeFor===r;return p`
      <div class="section-heading heading-row">
        <span>${_(this.hass,"section.memory")}</span>
        ${o?p`<button
                class="set-btn ${a?"active":""}"
                @click=${()=>this._toggleSaveMode(r)}
              >
                <ha-icon
                  icon=${a?"mdi:close":"mdi:content-save-edit-outline"}
                ></ha-icon>
                <span>${_(this.hass,a?"memory.cancel":"memory.set")}</span>
              </button>`:c}
      </div>
      ${a?p`<div class="hint">${_(this.hass,"memory.set_hint")}</div>`:c}
      <div class="tiles">${t.map(l=>this._memoryTile(l,a?r:void 0,e.stop))}</div>
    `}_memoryTile(e,t,i){let o=e.goto??e.save;if(t){let{save:a}=e,l=a&&this._actionTarget(a);return p`
        <button
          class="tile ${a?"save-mode":"is-disabled"}"
          ?disabled=${!a}
          @click=${()=>{!a||this._saveModeFor!==t||(this._saveModeFor=void 0,this._actionTarget(a)===l&&this._press(a))}}
        >
          <ha-icon class="icon" icon="mdi:content-save"></ha-icon>
          <span class="tile-label">${S(this.hass,o)}</span>
        </button>
      `}let r=!!e.goto;return r?this._actionTile(e.goto,i):p`
      <button
        class="tile ${r?"":"is-disabled"}"
        ?disabled=${!r}
        @click=${()=>e.goto&&this._press(e.goto)}
      >
        ${this._icon(o)}
        <span class="tile-label">${S(this.hass,o)}</span>
      </button>
    `}_lighting(e){let t=e.lights,i=t.light??t.switch;if(!Ct(e))return c;let o=i||t.state||t.level||t.numbers?.length||t.timer||t.toggle||t.cycle||t.timerMinutes||t.timerToggle||t.buttons?.length;return p`
      ${this._heading("section.lighting")}
      ${t.mood&&o?this._subheading("lighting.floor"):c}
      ${i?this._usesLightToggleFallback(e)?this._moreInfoRow(i):this._switchRow(i):c}
      ${t.switches?.map(r=>this._switchRow(r))}
      ${t.state?this._moreInfoRow(t.state):c}
      ${t.states?.map(r=>this._moreInfoRow(r))}
      ${t.level?this._moreInfoRow(t.level):c}
      ${t.numbers?.map(r=>this._moreInfoRow(r))}
      ${t.timer?this._moreInfoRow(t.timer):c}
      ${t.timerMinutes?this._moreInfoRow(t.timerMinutes):c}
      ${!t.timerAppliesImmediately&&(t.timerMinutes||t.timerToggle)?p`<div class="hint">${_(this.hass,"lighting.timer_pending")}</div>`:c}
      ${t.toggle||t.cycle||t.timerToggle||t.buttons?.length?p`<div class="tiles">
              ${t.toggle?this._tile(t.toggle,()=>this._press(t.toggle)):c}
              ${t.cycle?this._tile(t.cycle,()=>this._press(t.cycle)):c}
              ${t.timerToggle?this._tile(t.timerToggle,()=>this._press(t.timerToggle)):c}
              ${t.buttons?.map(r=>this._actionTile(r,e.stop))}
            </div>`:c}
      ${t.mood?p`
        ${this._subheading("lighting.mood")}
        ${t.mood.selects.map(r=>this._moreInfoRow(r))}
        ${t.mood.numbers.map(r=>this._moreInfoRow(r))}
        ${t.mood.toggle||t.mood.buttons?.length?p`<div class="tiles">
          ${t.mood.toggle?this._tile(t.mood.toggle,()=>this._press(t.mood.toggle)):c}
          ${t.mood.buttons?.map(r=>this._tile(r,()=>this._press(r)))}
        </div>`:c}
      `:c}
    `}_massage(e){let t=e.massage;return At(e)?p`
      ${this._heading("section.massage")}
      ${t.buttons.length?p`<div class="tiles">
              ${t.buttons.map(i=>this._actionTile(i,e.stop))}
            </div>`:c}
      ${t.switches?.map(i=>this._switchRow(i))}
      ${t.numbers.map(i=>this._moreInfoRow(i))}
      ${t.selects?.map(i=>this._moreInfoRow(i))}
      ${t.states?.map(i=>this._moreInfoRow(i))}
      ${t.timer?this._moreInfoRow(t.timer):c}
    `:c}_audio(e){if(!Rt(e))return c;let t=e.audio,i=t.previous||t.play_pause||t.next,o=t.volume||t.volume_down||t.volume_up;return p`
      ${this._heading("section.audio")}
      ${t.player?this._audioPlayer(t.player):c}
      ${i||o?p`
        <div class="audio-row">
          ${i?p`<div class="audio-buttons">
            ${t.previous?this._audioButton(t.previous,"mdi:skip-previous",e.stop):c}
            ${t.play_pause?this._audioButton(t.play_pause,"mdi:play-pause",e.stop):c}
            ${t.next?this._audioButton(t.next,"mdi:skip-next",e.stop):c}
          </div>`:c}
          ${t.volume?this._audioVolume(t.volume):c}
          ${t.volume_down||t.volume_up?p`<div class="audio-buttons">
            ${t.volume_down?this._audioButton(t.volume_down,"mdi:minus",e.stop):c}
            ${t.volume_up?this._audioButton(t.volume_up,"mdi:plus",e.stop):c}
          </div>`:c}
        </div>
      `:c}
      ${t.switches.map(r=>this._switchRow(r))}
      ${t.selects.map(r=>this._moreInfoRow(r))}
      ${t.numbers.map(r=>this._moreInfoRow(r))}
      ${t.buttons.length?p`<div class="tiles">
        ${t.buttons.map(r=>this._actionTile(r,e.stop))}
      </div>`:c}
      ${t.states.map(r=>this._moreInfoRow(r))}
    `}_audioPlayer(e){let t=this._state(e),i=Number(t?.attributes.supported_features??0),o=D=>(i&D)!==0,r=!this._available(e),a=(D,Q,_e)=>{let De=this._t(_e);return p`<button class="tile audio-button" aria-label=${De} title=${De}
        ?disabled=${r} @click=${()=>this._call("media_player",D,e)}>
        <ha-icon class="icon" icon=${Q}></ha-icon>
      </button>`},l=t?.state??"",d=o(B.TURN_ON)||o(B.TURN_OFF),h=["off","on","playing","paused"].includes(l),g=t?.attributes.volume_level,u=o(B.VOLUME_SET),y=typeof g=="number"&&Number.isFinite(g)?Math.round(g*100):void 0,f=t?.attributes.volume_step,x=typeof f=="number"&&f>0&&f<=1?Math.round(1/f):100,b=typeof g=="number"&&Number.isFinite(g)?Math.round(g*x):0,$=o(B.PREVIOUS_TRACK)||o(B.PLAY)||o(B.PAUSE)||o(B.NEXT_TRACK),C=!u&&o(B.VOLUME_STEP),q=S(this.hass,e);return p`
      ${d?h?this._toggleRow(e,l!=="off"):this._switchRow(e):this._moreInfoRow(e)}
      ${$||u||C?p`<div class="audio-row">
        ${$?p`<div class="audio-buttons">
          ${o(B.PREVIOUS_TRACK)?a("media_previous_track","mdi:skip-previous","audio.previous"):c}
          ${l!=="playing"&&o(B.PLAY)?a("media_play","mdi:play","audio.play"):c}
          ${l!=="paused"&&l!=="off"&&o(B.PAUSE)?a("media_pause","mdi:pause","audio.pause"):c}
          ${o(B.NEXT_TRACK)?a("media_next_track","mdi:skip-next","audio.next"):c}
        </div>`:c}
        ${u?p`<label class="audio-volume">
          <span class="audio-volume-label">
            <span>${q}</span>
            <span aria-hidden="true">${y===void 0?"\u2013":`${y}%`}</span>
          </span>
          <input type="range" aria-label=${q} min="0" max=${x} step="1"
            .value=${String(b)} ?disabled=${r}
            @change=${D=>{let Q=D.currentTarget,_e=Q.valueAsNumber/x;Q.value=String(b),this._call("media_player","volume_set",e,{volume_level:_e})}} />
        </label>`:c}
        ${C?p`<div class="audio-buttons">
          ${a("volume_down","mdi:minus","audio.volume_down")}
          ${a("volume_up","mdi:plus","audio.volume_up")}
        </div>`:c}
      </div>`:c}
    `}_audioButton(e,t,i){let o=Ge(this.hass,e);if(o)return this._heldActionTile(e,o,i,t);let r=S(this.hass,e);return p`<button class="tile audio-button"
      aria-label=${r} title=${r} ?disabled=${!this._available(e)}
      @click=${()=>this._press(e)}>
      <ha-icon class="icon" icon=${t}></ha-icon>
    </button>`}_audioVolume(e){let t=this._state(e),{min:i,max:o,step:r}=t?.attributes??{};if(typeof i!="number"||typeof o!="number"||typeof r!="number"||![i,o,r].every(Number.isFinite)||i>=o||r<=0)return this._moreInfoRow(e);let a=Number(t?.state),l=S(this.hass,e);return p`<label class="audio-volume">
      <span class="audio-volume-label">
        <span>${l}</span>
        <span aria-hidden="true">${this._stateText(e)}</span>
      </span>
      <input type="range" aria-label=${l} min=${i} max=${o} step=${r}
        .value=${String(Number.isFinite(a)?a:i)}
        ?disabled=${!this._available(e)}
        @change=${d=>this._call("number","set_value",e,{value:d.currentTarget.valueAsNumber})} />
    </label>`}_climate(e){let t=Ht(e);if(t.length===0)return c;let i=t.filter(o=>o.startsWith("button."));return p`
      ${this._heading("section.climate")}
      ${i.length?p`<div class="tiles">
            ${i.map(o=>this._actionTile(o,e.stop))}
          </div>`:c}
      ${t.filter(o=>!i.includes(o)).map(o=>this._moreInfoRow(o))}
    `}_connection(e){return!e.connect&&!e.disconnect?c:p`
      ${this._heading("section.connection")}
      <div class="tiles">
        ${e.connect?this._tile(e.connect,()=>this._press(e.connect),{icon:"mdi:bluetooth-connect",cls:"success"}):c}
        ${e.disconnect?this._tile(e.disconnect,()=>this._press(e.disconnect),{icon:"mdi:bluetooth-off"}):c}
      </div>
    `}_heading(e){return p`<div class="section-heading">${_(this.hass,e)}</div>`}_subheading(e){return p`<div class="lighting-heading">${_(this.hass,e)}</div>`}_tile(e,t,i={}){return p`
      <button class="tile ${i.cls??""}" @click=${t}>
        ${this._icon(e,i.icon)}
        <span class="tile-label">${S(this.hass,e)}</span>
      </button>
    `}_onRowKey(e,t){e.target===e.currentTarget&&(e.key==="Enter"||e.key===" ")&&(e.preventDefault(),t())}_toggleRow(e,t=this._state(e)?.state==="on"){let i=S(this.hass,e);return p`
      <div class="entity-row" @click=${()=>this._moreInfo(e)}>
        <button class="entity-row-details" @click=${o=>{o.stopPropagation(),this._moreInfo(e)}}>
          ${this._icon(e)}
          <div class="entity-row-text">
            <span>${i}</span>
            <span class="secondary">${this._stateText(e)}</span>
          </div>
        </button>
        <button
          class="toggle ${t?"on":""}"
          role="switch"
          aria-label=${i}
          aria-checked=${t?"true":"false"}
          @click=${o=>{o.stopPropagation(),this._toggle(e)}}
        >
          <span class="knob"></span>
        </button>
      </div>
    `}_switchRow(e){let t=this._state(e);if(t?.attributes.assumed_state!==!0&&(t?.state==="on"||t?.state==="off"))return this._toggleRow(e);let i=e.split(".",1)[0],o=S(this.hass,e),r=this._t("action.off"),a=this._t("action.on");return p`
      <div class="entity-row" role="group" aria-label=${o}>
        <button class="entity-row-details" aria-label=${o} @click=${()=>this._moreInfo(e)}>
          ${this._icon(e)}
          <span class="entity-row-text">
            <span>${o}</span>
            <span class="secondary">${this._stateText(e)}</span>
          </span>
        </button>
        <button class="dialog-btn" aria-label=${`${o}: ${r}`}
          @click=${()=>this._call(i,"turn_off",e)}>${r}</button>
        <button class="dialog-btn" aria-label=${`${o}: ${a}`}
          @click=${()=>this._call(i,"turn_on",e)}>${a}</button>
      </div>
    `}_moreInfoRow(e){let t=S(this.hass,e);return p`
      <div
        class="entity-row"
        role="button"
        tabindex="0"
        @click=${()=>this._moreInfo(e)}
        @keydown=${i=>this._onRowKey(i,()=>this._moreInfo(e))}
      >
        ${this._icon(e)}
        <div class="entity-row-text">
          <span>${t}</span>
        </div>
        <span class="secondary value">${this._stateText(e)}</span>
      </div>
    `}_icon(e,t){let i=this._state(e);return i?p`<ha-state-icon
        class="icon"
        .hass=${this.hass}
        .stateObj=${i}
      ></ha-state-icon>`:p`<ha-icon class="icon" icon=${t??"mdi:bed"}></ha-icon>`}_notice(e){return this._resetPositionActions(),p`<ha-card><div class="notice">${_(this.hass,e)}</div></ha-card>`}_estimateSideKey(e,t){let i=[e.estimateRemote,e.stop,...e.motors.flatMap(o=>[o.estimate,o.reference])];for(let o of i){let r=o?this._state(o)?.attributes.bed_side:void 0;if(r==="left"||r==="right")return r}return t===0?"left":"right"}_t(e,t){return _(this.hass,e,t)}_contextEstimates(e){return e.sides.flatMap(t=>me(this.hass,t.motors))}_estimatesByKey(e){return Object.fromEntries(e.sides.map(t=>[t.key,me(this.hass,t.motors)]))}_estimateService(e,t,i={}){return this.hass?.callService(j,e,{device_id:t.deviceId,...t.side?{side:t.side}:{},...i})??Promise.resolve()}_toast(e){this.dispatchEvent(new CustomEvent("hass-notification",{detail:{message:e},bubbles:!0,composed:!0}))}_positionHeading(e){let t=$t(e);return t?p`<div class="section-heading heading-row">
      <span>${this._t("section.position")}</span>
      <span class="estimate-chip chip-${t}">${this._t(`estimate.chip_${t}`)}</span>
    </div>`:this._heading("section.position")}_estimateValues(e){return e.map(t=>`${this._motorName({key:t.motor})} ${Z({...t,state:t.percent===void 0?"unknown":"tracking"},(i,o)=>this._t(i,o))}`).join(", ")}_estimateAlertTemplate(e,t){let i=wi(t);if(!i)return c;let o,r,a=p`<button class="set-btn" @click=${()=>this._openReference(e)}>
      ${this._t("estimate.set_reference")}</button>`;if(i.kind==="calibrate")o=this._t("estimate.alert_calibrate"),r=p`<button class="set-btn" @click=${this._openSettings}>
        ${this._t("estimate.calibrate_now")}</button>`;else if(i.kind==="unconfirmed")o=this._t("estimate.alert_unconfirmed",{values:this._estimateValues(i.estimates)}),r=p`<button class="set-btn" @click=${()=>void this._estimateService("estimate_confirm_unchanged",e).catch(()=>{})}>
        ${this._t("estimate.unchanged")}</button>${a}`;else{let l=`estimate.reason_${i.reason??"not_referenced"}`,d=this._t(l);o=this._t("estimate.alert_unknown",{reason:d===l?this._t("estimate.reason_not_referenced"):d}),r=a}return p`<div class="estimate-alert alert-${i.kind}" role="status">
      <ha-icon icon=${i.kind==="calibrate"?"mdi:tune-variant":"mdi:alert-outline"}></ha-icon>
      <span class="estimate-alert-text">${o}</span>
      <div class="estimate-alert-actions">${r}</div>
    </div>`}_estimateOverview(e){let t=e.sides.flatMap(i=>{let o=me(this.hass,i.motors);return o.length?[{side:i,estimates:o}]:[]});return t.length===0?c:p`<div class="estimate-overview">
      ${t.map(({side:i,estimates:o})=>p`<div class="estimate-overview-row">
        <span class="estimate-overview-side">${i.label}</span>
        ${Ze(o)?p`<span>${o.map(r=>`${this._motorName({key:r.motor})} ${Z(r,(a,l)=>this._t(a,l))}`).join(" \xB7 ")}</span>`:p`<span>${this._t("estimate.unknown")} ·
              <button class="link-btn" @click=${()=>this._openReference({deviceId:i.deviceId,paired:!0,sides:[i],savedPositions:e.savedPositions})}>${this._t("estimate.set_reference")}</button></span>`}
      </div>`)}
    </div>`}_savedPositions(e){if(!e.savedPositions)return c;let t=this._contextEstimates(e),i=kt(xt(this.hass,e.savedPositions),e.sides.map(d=>d.key));if(t.length===0&&i.length===0)return c;let o=this._estimatesByKey(e),r=this._savedEditFor===e.deviceId,a=Ze(t),l=e.sides.map(d=>o[d.key]??[]);return p`
      <div class="section-heading heading-row">
        <span>${this._t("section.saved_positions")}</span>
        ${i.length?p`<button class="set-btn ${r?"active":""}"
              @click=${()=>{this._savedEditFor=r?void 0:e.deviceId}}>
              <ha-icon icon=${r?"mdi:check":"mdi:pencil-outline"}></ha-icon>
              <span>${this._t(r?"estimate.done":"estimate.edit")}</span>
            </button>`:c}
      </div>
      ${r?p`<div class="hint">${this._t("estimate.edit_hint")}</div>`:c}
      <div class="tiles">
        ${i.map(d=>{let h=xi(d,o),g=e.paired?$i(d):"bed";return p`<button
            class="tile ${r?"save-mode":""} ${!r&&!h?"is-disabled":""}"
            ?disabled=${!r&&!h}
            @click=${()=>r?this._openEdit(e,d):this._recall(e,d)}>
            <ha-icon class="icon" icon=${r?"mdi:pencil-outline":"mdi:bookmark-outline"}></ha-icon>
            <span class="tile-label">${d.name}</span>
            ${g!=="bed"?p`<span class="tile-sublabel">${this._t(`estimate.scope_${g}`)}</span>`:c}
          </button>`})}
        ${r?c:(e.matchSides??[]).map(d=>this._matchTile(d,l))}
        <button class="tile ${a?"":"is-disabled"}" ?disabled=${!a}
          @click=${()=>{this._estimateDialog={kind:"save",ctx:e,name:"",button:!0}}}>
          <ha-icon class="icon" icon="mdi:bookmark-plus-outline"></ha-icon>
          <span class="tile-label">${this._t("estimate.save")}</span>
        </button>
      </div>
      <div class="hint estimate-footer">${this._t("estimate.footer")}</div>
    `}_matchTile(e,t){let i=ki(this._state(e)?.attributes.motors,t);return p`<button class="tile ${i?"":"is-disabled"}" ?disabled=${!i}
      @click=${()=>{this._hold.abandon(),this._call("button","press",e)}}>
      ${this._icon(e)}
      <span class="tile-label">${S(this.hass,e)}</span>
    </button>`}_recall(e,t){this._hold.abandon(),this._estimateService("estimate_recall_position",{...e,side:void 0},{position:t.id}).then(()=>this._toast(this._t("estimate.recalled",{name:t.name}))).catch(()=>{})}_openReference(e){this._estimateDialog={kind:"reference",ctx:e,choice:"flat",phase:"choose"}}_openEdit(e,t){this._estimateDialog={kind:"edit",ctx:e,position:t,name:t.name,button:t.button}}_stopEstimate(e){this._estimateService("stop_all",e).catch(()=>{})}updated(e){super.updated(e);let t=this.renderRoot?.querySelector?.("dialog.estimate-dialog");t&&!t.open&&t.showModal()}_estimateDialogTemplate(){let e=this._estimateDialog;if(!e)return c;let t=e.kind==="confirm"?this._confirmDialog(e.entityId):e.kind==="reference"?this._referenceDialog(e):e.kind==="save"?this._saveDialog(e):this._editDialog(e);return p`<dialog class="estimate-dialog" @close=${this._closeEstimateDialog}>
      ${t}
    </dialog>`}_confirmDialog(e){let t=this._estimateDialog,i=S(this.hass,e),o=this.hass?.states[e]?.attributes,r=o?.card_role==="save",a=o?.confirmation_key?`confirm.${o.confirmation_key}`:r?"action.confirm":"action.confirm_send";return p`
      <p>${this._t(a,{action:i})}</p>
      <div class="dialog-actions">
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" @click=${()=>{t?.kind!=="confirm"||this._estimateDialog!==t||(this._closeEstimateDialog(),this._actionTarget(e)===t.target&&this._sendPress(e,!0))}}>${i}</button>
      </div>`}_dialogMotors(e){let t=this._contextEstimates(e).filter(i=>i.state!=="not_calibrated").map(i=>i.motor);return[...new Set(t)]}_updateDialog(e,t){this._estimateDialog===e&&(this._estimateDialog=t)}_referenceDialog(e){let t=this._dialogMotors(e.ctx),i=t.map(h=>this._motorName({key:h})).join(", "),o=[{value:"flat",title:this._t("estimate.ref_flat"),detail:this._t(t.length===1?"estimate.ref_flat_detail_one":"estimate.ref_flat_detail",{motors:i})},{value:"lower",title:this._t("estimate.ref_lower"),detail:this._t("estimate.ref_lower_detail")},...t.length>1?t.map(h=>({value:`only:${h}`,title:this._t("estimate.ref_only",{motor:this._motorName({key:h})}),detail:this._t("estimate.ref_only_detail")})):[]],r=e.choice==="lower"&&e.phase==="choose",a=e.choice.startsWith("only:")?[e.choice.slice(5)]:t,l=()=>{if(!(this._estimateDialog!==e||e.phase==="lowering")){if(r){let h={...e,phase:"lowering"};this._estimateDialog=h,this._estimateService("lower_to_flat",e.ctx).then(()=>{this._estimateDialog===h&&(this._estimateDialog={...e,phase:"lowered"})},()=>{this._estimateDialog===h&&(this._estimateDialog={...e,phase:"choose"})});return}this._estimateService("estimate_set_reference",e.ctx,{motors:a}).catch(()=>{}),this._estimateDialog=void 0}},d=e.phase==="lowering"?"estimate.ref_lowering_running":e.phase==="lowered"?"estimate.ref_lowering":"estimate.ref_text";return p`
      <h2>${this._t("estimate.ref_title")}</h2>
      <p class="dialog-text">${this._t(d)}</p>
      ${e.phase!=="choose"?c:p`<div class="dialog-choices" role="radiogroup">
        ${o.map(h=>p`<label class="dialog-choice">
          <input type="radio" name="reference" .checked=${e.choice===h.value}
            @change=${()=>this._updateDialog(e,{...e,choice:h.value})} />
          <span><strong>${h.title}</strong><span class="dialog-detail">${h.detail}</span></span>
        </label>`)}
      </div>`}
      <div class="dialog-actions">
        ${e.phase==="lowering"?p`<button class="dialog-btn danger" @click=${()=>{this._estimateDialog===e&&(this._stopEstimate(e.ctx),this._estimateDialog={...e,phase:"choose"})}}>${this._t("action.stop")}</button>`:c}
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" ?disabled=${e.phase==="lowering"} @click=${l}>
          ${this._t(r?"estimate.ref_lower_start":"estimate.ref_confirm")}</button>
      </div>`}_estimateList(e){return p`<div class="dialog-values">
      ${e.sides.flatMap(t=>me(this.hass,t.motors).map(i=>p`
        <div class="dialog-value"><span>${e.paired?`${t.label} `:""}${this._motorName({key:i.motor})}</span>
          <span>${Z(i,(o,r)=>this._t(o,r))}</span></div>`))}
    </div>`}_saveDialog(e){let t=e.name.trim(),i=()=>{this._estimateDialog!==e||!t||(this._estimateService("estimate_save_position",e.ctx,{name:t,create_button:e.button}).catch(()=>{}),this._estimateDialog=void 0)};return p`
      <h2>${this._t("estimate.save_title")}</h2>
      <label class="dialog-field"><span>${this._t("estimate.name")}</span>
        <input type="text" maxlength="40" .value=${e.name}
          @input=${o=>this._updateDialog(e,{...e,name:o.target.value})} />
      </label>
      ${this._estimateList(e.ctx)}
      <label class="dialog-check">
        <input type="checkbox" .checked=${e.button}
          @change=${o=>this._updateDialog(e,{...e,button:o.target.checked})} />
        <span><strong>${this._t("estimate.create_button")}</strong>
          <span class="dialog-detail">${this._t("estimate.create_button_detail")}</span></span>
      </label>
      <p class="dialog-text">${this._t("estimate.save_note")}</p>
      <div class="dialog-actions">
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" ?disabled=${!t} @click=${i}>${this._t("estimate.save_confirm")}</button>
      </div>`}_editDialog(e){let{position:t,ctx:i}=e,o=this._estimatesByKey(i),a=Object.keys(t.beds).every(f=>Ze(o[f]??[])),l=e.name.trim(),d=(f,x={})=>{this._estimateDialog===e&&(this._estimateService(f,{...i,side:void 0},{position:t.id,...x}).catch(()=>{}),this._estimateDialog=void 0)},h=kt(xt(this.hass,i.savedPositions),i.sides.map(f=>f.key)),g=h.findIndex(f=>f.id===t.id),u=f=>{this._estimateDialog===e&&this._estimateService("estimate_move_position",{...i,side:void 0},{position:t.id,direction:f}).catch(()=>{})},y=f=>f==="bed"?"":`${this._t(`card.${f}_side`)} `;return p`
      <h2>${this._t("estimate.edit_title",{name:t.name})}</h2>
      <label class="dialog-field"><span>${this._t("estimate.name")}</span>
        <input type="text" maxlength="40" .value=${e.name}
          @input=${f=>this._updateDialog(e,{...e,name:f.target.value})} />
      </label>
      <div class="dialog-values">
        <div class="dialog-value dialog-value-head"><span></span>
          <span>${this._t("estimate.saved")}</span><span>${this._t("estimate.now")}</span></div>
        ${Object.entries(t.beds).flatMap(([f,x])=>Object.entries(x).map(([b,$])=>{let C=o[f]?.find(q=>q.motor===b);return p`<div class="dialog-value">
              <span>${y(f)}${this._motorName({key:b})}</span>
              <span>${Math.round($)}%</span>
              <span>${C?Z(C,(q,D)=>this._t(q,D)):"-"}</span>
            </div>`}))}
      </div>
      ${h.length>1?p`<div class="dialog-order">
        <button class="dialog-btn" ?disabled=${g<=0}
          @click=${()=>u("earlier")}>${this._t("estimate.move_earlier")}</button>
        <button class="dialog-btn" ?disabled=${g<0||g>=h.length-1}
          @click=${()=>u("later")}>${this._t("estimate.move_later")}</button>
      </div>`:c}
      <label class="dialog-check">
        <input type="checkbox" .checked=${e.button}
          @change=${f=>this._updateDialog(e,{...e,button:f.target.checked})} />
        <span><strong>${this._t("estimate.create_button")}</strong>
          <span class="dialog-detail">${this._t("estimate.create_button_detail")}</span></span>
      </label>
      ${a?c:p`<p class="dialog-text">${this._t("estimate.update_blocked")}</p>`}
      <div class="dialog-actions">
        <button class="dialog-btn danger" @click=${()=>d("estimate_delete_position")}>${this._t("estimate.delete")}</button>
        <button class="dialog-btn" ?disabled=${!a} @click=${()=>d("estimate_update_position")}>${this._t("estimate.update")}</button>
        <button class="dialog-btn primary" ?disabled=${!l}
          @click=${()=>d("estimate_rename_position",{name:l,create_button:e.button})}>${this._t("estimate.save_confirm")}</button>
      </div>`}_state(e){return this.hass?.states[e]}_title(e=this._config?.device_id){return this._config?.name?this._config.name:G(this.hass,e)??_(this.hass,"card.default_name")}_motorName(e){let t=`motor.${e.key}`,i=_(this.hass,t);if(i!==t)return i;let o=e.key.split("_").map(a=>a.charAt(0).toUpperCase()+a.slice(1)).join(" "),r=e.cover??e.nameFrom;return r?S(this.hass,r,o):o}_angle(e){let t=e.angle??e.position;if(!t)return;let i=Number.parseFloat(this._state(t)?.state??"");return Number.isFinite(i)?i:void 0}_readout(e){let t=e.angle??e.position;if(t){let o=this._angle(e);if(o===void 0)return;let r=this._state(t)?.attributes.unit_of_measurement,a=e.angle?"\xB0":"%";return`${Math.round(o)}${typeof r=="string"?r:a}`}let i=Pe(this.hass,e);if(i)return Z(i,(o,r)=>_(this.hass,o,r));if(e.cover){let o=this._state(e.cover)?.attributes.current_position;return typeof o=="number"?`${Math.round(o)}%`:void 0}}_stateText(e){let t=this._state(e);if(!t)return"";let i=this.hass?.formatEntityState;return typeof i=="function"?i(t):t.state}_collectWatched(e){let t=new Set;for(let i of e.motors)[i.cover,i.up,i.down,i.angle,i.position,i.estimate,i.reference].forEach(o=>o&&t.add(o));[e.estimateRemote,e.savedPositions,...e.matchSides??[]].forEach(i=>i&&t.add(i)),[...e.presets,...e.presetSaves].forEach(i=>t.add(i));for(let i of e.memory)[i.goto,i.save].forEach(o=>o&&t.add(o));return[e.stop,e.synchro,e.controlSide,e.connect,e.disconnect,e.connectivity,e.lights.light,e.lights.switch,e.lights.state,...e.lights.states??[],e.lights.level,e.lights.toggle,e.lights.cycle,e.lights.timer,e.lights.timerMinutes,e.lights.timerToggle,e.lights.mood?.toggle,e.massage.timer].forEach(i=>i&&t.add(i)),e.firmness.forEach(i=>t.add(i)),[...e.extraStops??[],...e.motorExtras??[]].forEach(i=>t.add(i)),e.massage.buttons.forEach(i=>t.add(i)),e.lights.buttons?.forEach(i=>t.add(i)),e.lights.numbers?.forEach(i=>t.add(i)),e.massage.numbers.forEach(i=>t.add(i)),e.massage.selects?.forEach(i=>t.add(i)),e.massage.states?.forEach(i=>t.add(i)),e.massage.switches?.forEach(i=>t.add(i)),ye(e.audio).forEach(i=>t.add(i)),e.lights.switches?.forEach(i=>t.add(i)),e.lights.mood?.selects.forEach(i=>t.add(i)),e.lights.mood?.numbers.forEach(i=>t.add(i)),e.lights.mood?.buttons?.forEach(i=>t.add(i)),e.utility.forEach(i=>t.add(i)),e.utilityNumbers?.forEach(i=>t.add(i)),e.utilitySelects?.forEach(i=>t.add(i)),e.utilityStates?.forEach(i=>t.add(i)),e.utilitySwitches?.forEach(i=>t.add(i)),e.climate.entities.forEach(i=>t.add(i)),e.climate.selects.forEach(i=>t.add(i)),e.climate.numbers.forEach(i=>t.add(i)),[...t]}_startHold(e,t,i,o,r,a){let l=null;if(e instanceof KeyboardEvent){if(e.key!=="Enter"&&e.key!==" "||(e.preventDefault(),e.repeat))return}else{if(e.button!==0||!e.isPrimary)return;e.currentTarget.setPointerCapture?.(e.pointerId),e.preventDefault(),l=e.pointerId}if(o&&t.holdEntityId===o&&this._hold.heldKey!==null){ie(this._hold,o,r,void 0,this.hass);return}if(this._hold.tapMoving){this._hold.endTap();return}!((t.heldControls?.[i]??t.heldControl)?.scopedRelease===!0)&&!O(t,i)&&this._markCompactTarget(t,o),this._hold.start(t,i,l,o,r??(o?[o]:[]),a,e instanceof KeyboardEvent?e.key:null,F(this.hass,o??t.holdEntityId??t.cover??t[i]))}_activateWithoutPointer(e,t,i,o,r){if(e.detail!==0)return;if(o&&t.holdEntityId===o){ie(this._hold,o,r,void 0,this.hass);return}if(this._hold.tapMoving){this._hold.endTap();return}if(this._hold.heldKey!==null)return;(t.heldControls?.[i]??t.heldControl)?.scopedRelease===!0||this._markCompactTarget(t,o),this._hold.claimStopScope([...r??[],...o?[o]:[],...t.cover?[t.cover]:[]],F(this.hass,o??t.holdEntityId??t.cover??t[i])),Gt(this.hass,t,i)}_tapMove(e,t,i,o,r){!this._hold.tapMoving&&!O(e,t)&&this._markCompactTarget(e,i),this._hold.tap(e,t,i,o??(i?[i]:[]),r,F(this.hass,i??e.holdEntityId??e.cover??e[t]))}_retireCompactTargets(e,t){let i=e.cover??e.holdEntityId??e[t],o=F(this.hass,i);for(let[r,a]of[...this._compactStopTargets])if(!(r!==i&&!(o&&a.target&&ve(o,a.target)))&&(this._compactStopTargets.delete(r),!a.pending&&a.target?.side==="both"&&o?.side!=="both"&&this.hass))for(let{bed:l}of V(this.hass,this._config?.device_id))for(let d of Le(l)){let h=F(this.hass,d);o&&h&&!ve(o,h)&&ve(a.target,h)&&!this._compactStopTargets.has(d)&&this._retainCompactTarget(d)}}_markCompactTarget(e,t){this._config?.layout==="compact"&&(t?this._retainCompactTarget(t):e.cover&&this._retainCompactTarget(e.cover),this.requestUpdate())}_endPointerHold(e,t,i){this._hold.endFromPointer(t,e.pointerId,e.type!=="pointerup"||e.button===0,i,e.type==="pointercancel")}_endKeyHold(e,t,i){e.key!=="Enter"&&e.key!==" "||(e.stopPropagation(),this._hold.endKeyboard(t,i,e.key))}_endHold(e,t,i=!1){this._hold.end(e,t,i)}_motorStop(e,t,i){if(this._hold.tapMoving&&this._hold.tapDirection(e)===void 0&&this._hold.endTap(),e.cover){i?.length?ie(this._hold,e.cover,[...i,e.cover],e.coverStopScope==="side"?void 0:e.key,this.hass):(this._hold.stopCover(e,F(this.hass,e.cover),e.coverStopScope??"motor",t,nt(this.hass,e.cover)),this._cover(e.cover,"stop_cover"));return}ie(this._hold,t,i,void 0,this.hass)}_toggleSaveMode(e){this._saveModeFor=this._saveModeFor===e?void 0:e}_call(e,t,i,o){this.hass?.callService(e,t,{...o,entity_id:i})?.catch(()=>{})}_press(e){if(this.hass?.states[e]?.attributes.requires_confirmation===!0){this._estimateDialog={kind:"confirm",entityId:e,target:this._actionTarget(e)};return}this._sendPress(e)}_sendPress(e,t=!1){this._hold.retireTap(),t?this.hass?.callService("adjustable_bed","press_confirmed",{entity_id:e,confirmed:!0})?.catch(()=>{}):this._call("button","press",e)}_cover(e,t){this._call("cover",t,e)}_toggle(e){this._call("homeassistant","toggle",e)}_setEntities(e,t){this.hass?.callService("homeassistant",t?"turn_on":"turn_off",{entity_id:e})?.catch(()=>{})}_moreInfo(e){this.dispatchEvent(new CustomEvent("hass-more-info",{detail:{entityId:e},bubbles:!0,composed:!0}))}};R.styles=xe`
    .bed-details-dialog {
      box-sizing: border-box;
      width: min(560px, calc(100vw - 24px));
      max-height: calc(100dvh - 32px);
      padding: 0;
      overflow: auto;
      color: var(--primary-text-color);
      background: var(--card-background-color, #fff);
      border: 1px solid var(--divider-color);
      border-radius: 16px;
      box-shadow: 0 16px 60px #0006;
    }
    .bed-details-dialog::backdrop { background: #0009; }
    .bed-details-heading {
      position: sticky; top: 0; z-index: 1;
      display: flex; align-items: center; justify-content: space-between;
      gap: 12px; padding: 8px 16px;
      background: var(--card-background-color, #fff);
      border-bottom: 1px solid var(--divider-color);
    }
    .bed-details-close {
      border: 0; background: transparent; color: inherit;
      width: 44px; height: 44px; font-size: 20px; cursor: pointer;
    }
    .bed-details-content { padding: 8px; }
    .compact-card { padding: 13px; }
    .compact-header { display: grid; grid-template-columns: minmax(0, 1fr) 24px;
      align-items: center; gap: 8px; min-height: 22px; padding: 0 2px 9px; }
    .compact-header .title { font-size: 14px; line-height: 22px; font-weight: 700; }
    .compact-open { display: grid; place-items: center; padding: 0; border: 0;
      background: none; color: var(--secondary-text-color); cursor: pointer;
      width: 24px; height: 22px; }
    .compact-open ha-icon { --mdc-icon-size: 16px; }
    .compact-card .compact-tabs { margin: 0; }
    .compact-tabs .pane-tab {
      min-height: 38px; height: auto; padding: 4px 5px; gap: 4px;
      font-size: 11px;
    }
    .compact-tabs .dual-swatch, .compact-readouts .dual-swatch { width: 6px; height: 6px; }
    .compact-tabs .compact-tab-label { min-width: 0; }
    .compact-target { color: var(--secondary-text-color); font-size: .8rem; padding: 6px 0; }
    .compact-graphic { position: relative; display: block; box-sizing: border-box; width: 100%; padding: 0;
      border: 0; border-radius: 8px; background: none; color: var(--primary-text-color); }
    button.compact-graphic { cursor: pointer; }
    .compact-estimate-chip { position: absolute; top: 0; right: 0; }
    .compact-graphic .bed-graphic { display: block; width: 100%; height: 132px; max-width: 300px; margin: auto; }
    .compact-glance .compact-graphic .bed-graphic { height: 112px; }
    .compact-no-position { min-height: 90px; display: flex; flex-direction: column;
      align-items: center; justify-content: center; gap: 8px; font-size: .75rem;
      color: var(--secondary-text-color); }
    .compact-no-position ha-icon { --mdc-icon-size: 36px; }
    .compact-readouts { display: flex; justify-content: space-between; gap: 8px;
      padding: 0 2px 12px; font-size: 11px; line-height: 17px; color: var(--secondary-text-color); }
    .compact-readouts > div { min-width: 0; display: flex; align-items: center; gap: 5px; }
    .compact-side-name { display: inline-flex; align-items: center; gap: 5px; min-width: 0; }
    .compact-side-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden;
      clip-path: inset(50%); white-space: nowrap; }
    .compact-names { justify-content: center; flex-wrap: wrap; gap: 19px; padding: 4px 0 3px; }
    .compact-position { font-weight: 500; overflow-wrap: anywhere; }
    .side-theme .dual-swatch { background: var(--primary-color); }
    .compact-card .compact-actions { grid-template-columns: repeat(auto-fit, minmax(64px, 1fr)); gap: 7px; }
    .compact-actions .tile { min-height: 54px; padding: 5px 4px; gap: 2px;
      justify-content: center; }
    .compact-actions .tile .icon, .compact-actions .tile ha-icon { --mdc-icon-size: 22px; }
    .compact-actions .tile-label { font-size: 11px; line-height: 17px;
      white-space: normal; overflow-wrap: anywhere; }
    .compact-stop ha-icon { color: var(--error-color); }
    .compact-actions .tile:disabled { opacity: .45; cursor: default; }
    .compact-card .compact-motors { gap: 6px; margin: 0 0 10px; }
    .compact-motors .row { padding: 0; border: 0; border-radius: 0; gap: 6px; }
    .compact-motors .row-label { font-size: 12px; }
    .compact-connections { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px;
      font-size: .72rem; color: var(--secondary-text-color); }
    .compact-connections > span { display: inline-flex; align-items: center; gap: 5px; }
    .no-animation .bed-panel, .no-animation .dual-bed-panel { transition: none; }
    button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
    @container bed-card (max-width: 258px) {
      .compact-card { padding: 10px; }
      .compact-header { min-height: 19px; }
      .compact-header .title { font-size: 12px; line-height: 19px; }
      .compact-open { height: 19px; }
      .compact-graphic .bed-graphic { height: 96px; }
      .compact-readouts { font-size: 9px; line-height: 14px; gap: 3px; padding-bottom: 10px; }
      .compact-tabs .pane-tab { min-height: 34px; font-size: 10px; }
      .compact-actions .tile { min-height: 44px; padding: 2px 3px; }
      .compact-actions .tile-label { font-size: 10px; line-height: 15px; }
      .compact-actions .tile .icon, .compact-actions .tile ha-icon { --mdc-icon-size: 20px; }
    }
    @media (prefers-reduced-motion: reduce) {
      :host .bed-panel, :host .dual-bed-panel { transition: none; }
      :host .pane { animation: none; }
    }

    :host {
      display: block;
      container: bed-card / inline-size;
      --ab-gap: 10px;
      --ab-control-surface: color-mix(in srgb, var(--card-background-color) 94%, var(--primary-text-color));
      --ab-control-border: color-mix(in srgb, var(--card-background-color) 85%, var(--primary-text-color));
      --ab-side-left-rgb: 115, 182, 237;
      --ab-side-right-rgb: 237, 144, 158;
    }
    ha-card {
      padding: 12px 12px 16px;
      overflow: hidden;
    }
    .header {
      /* Reserve the optional Bluetooth action across paired tab changes. */
      display: grid;
      grid-template-columns: 22px minmax(0, 1fr) 32px;
      min-height: 32px;
      align-items: center;
      gap: 10px;
      padding: 4px 4px 8px;
    }
    .header-icon {
      color: var(--state-icon-color, var(--primary-text-color));
      --mdc-icon-size: 22px;
    }
    .title {
      font-size: 1rem;
      font-weight: 700;
      color: var(--primary-text-color);
      flex: 1;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .conn {
      box-sizing: border-box;
      width: 32px;
      height: 32px;
      align-items: center;
      justify-content: center;
      border: none;
      background: none;
      cursor: pointer;
      padding: 4px;
      border-radius: 50%;
      display: inline-flex;
      --mdc-icon-size: 20px;
    }
    .conn.ok {
      color: var(--success-color, var(--state-active-color, #43a047));
    }
    .conn.connecting {
      color: var(--warning-color, var(--state-active-color, #ff9800));
    }
    .conn.idle {
      color: var(--info-color, var(--secondary-text-color));
    }
    .conn.off {
      color: var(--secondary-text-color);
    }
    .section-heading {
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--secondary-text-color);
      padding: 14px 4px 8px;
    }
    .lighting-heading {
      font-size: 0.85rem;
      font-weight: 600;
      color: var(--secondary-text-color);
      padding: 12px 4px 4px;
    }
    .pane-tabs {
      display: grid;
      grid-template-columns: repeat(var(--pane-count, 3), minmax(0, 1fr));
      gap: 3px;
      padding: 3px;
      margin: 0 0 6px;
      border-radius: 9px;
      background: color-mix(in srgb, var(--card-background-color) 45%,
        var(--primary-background-color, var(--card-background-color)));
    }
    .pane-tab {
      min-width: 0;
      min-height: 44px;
      padding: 4px 8px;
      border: 0;
      border-radius: 6px;
      background: transparent;
      color: var(--primary-text-color);
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 5px;
      font: inherit;
      font-size: .8rem;
      font-weight: 400;
      transition: background .15s ease;
      user-select: none;
      touch-action: manipulation;
    }
    .pane-tab .dual-swatch { width: 6px; height: 6px; }
    .pane-tab span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .pane-tab:hover { background: var(--ab-control-surface); }
    .pane-tab.active {
      background: color-mix(in srgb, var(--secondary-background-color), var(--primary-color) 12%);
    }
    .connection-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--disabled-text-color);
      flex: none;
    }
    .connection-dot.connected {
      background: var(--success-color, var(--state-active-color, #43a047));
    }
    .connection-dot.connecting {
      background: var(--warning-color, var(--state-active-color, #ff9800));
    }
    .connection-dot.idle {
      background: var(--info-color, var(--secondary-text-color));
    }
    .connection-dot.disconnected {
      background: var(--error-color);
    }
    .pane {
      animation: ab-pane-in 0.16s ease-out;
    }
    @keyframes ab-pane-in {
      from {
        opacity: 0;
        transform: translateY(2px);
      }
      to {
        opacity: 1;
        transform: translateY(0);
      }
    }
    .heading-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .set-btn {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      border: 1px solid var(--ab-control-border);
      background: var(--ab-control-surface);
      color: var(--primary-color);
      border-radius: 999px;
      padding: 4px 12px 4px 9px;
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: 0.02em;
      text-transform: none;
      cursor: pointer;
      --mdc-icon-size: 16px;
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .set-btn:hover {
      background: var(--secondary-background-color);
    }
    .set-btn.active {
      background: var(--primary-color);
      border-color: var(--primary-color);
      color: var(--text-primary-color, #fff);
    }
    .hint {
      font-size: 0.8rem;
      color: var(--secondary-text-color);
      padding: 0 6px 8px;
    }
    .tile.save-mode {
      border-color: var(--primary-color);
      border-style: dashed;
    }
    .tile.save-mode .icon {
      color: var(--primary-color);
    }
    .tile.is-disabled {
      opacity: 0.4;
      cursor: default;
    }
    .graphic {
      display: flex;
      justify-content: center;
      padding: 4px 8px 0;
    }
    .bed-graphic {
      width: 100%;
      max-width: 350px;
      height: auto;
      overflow: visible;
    }
    .bed-graphic-theme {
      --ab-graphic-rgb: var(--rgb-primary-color, 33, 150, 243);
    }
    .bed-graphic-left {
      --ab-graphic-rgb: var(--ab-side-left-rgb);
    }
    .bed-graphic-right {
      --ab-graphic-rgb: var(--ab-side-right-rgb);
    }
    .bed-graphic.is-moving {
      opacity: 0.95;
    }
    /* How a panel's position is known (#601). Only measured feedback is solid.
       Set per panel, so a lumbar section follows the same rule. */
    .bed-panel.is-estimated .bed-surface,
    .dual-bed-panel.is-estimated .dual-bed-surface {
      fill-opacity: 0.45;
      stroke-width: 1.5;
      stroke-dasharray: 5 4;
    }
    .bed-panel.is-estimated .bed-surface { stroke: rgb(var(--ab-graphic-rgb)); }
    .dual-bed-panel.is-estimated .dual-bed-surface { stroke: currentColor; }
    .is-unconfirmed .bed-surface,
    .is-unconfirmed .dual-bed-surface {
      fill: var(--secondary-text-color);
      fill-opacity: 0.3;
      stroke: var(--secondary-text-color);
      stroke-width: 1.5;
      stroke-dasharray: 5 4;
    }
    .is-unknown .bed-surface,
    .is-unknown .dual-bed-surface {
      fill-opacity: 0.08;
      stroke: var(--secondary-text-color);
      stroke-width: 1.5;
      stroke-dasharray: 1 3;
      stroke-linecap: round;
    }
    .estimate-chip {
      border-radius: 999px;
      padding: 2px 8px;
      font-size: 0.66rem;
      letter-spacing: 0.06em;
      background: color-mix(in srgb, var(--primary-color) 16%, transparent);
      color: var(--primary-color);
    }
    .estimate-chip.chip-unconfirmed,
    .estimate-chip.chip-unknown {
      background: color-mix(in srgb, var(--warning-color, #ffa600) 18%, transparent);
      color: var(--warning-color, #ffa600);
    }
    .estimate-alert {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      gap: 6px 10px;
      align-items: start;
      margin: 10px 2px 2px;
      padding: 10px 12px;
      border-radius: 9px;
      background: color-mix(in srgb, var(--warning-color, #ffa600) 12%, transparent);
      color: var(--primary-text-color);
      font-size: 0.82rem;
      --mdc-icon-size: 20px;
    }
    .estimate-alert.alert-calibrate {
      background: color-mix(in srgb, var(--primary-color) 12%, transparent);
    }
    .estimate-alert > ha-icon {
      color: var(--warning-color, #ffa600);
    }
    .estimate-alert.alert-calibrate > ha-icon {
      color: var(--primary-color);
    }
    .estimate-alert-actions {
      grid-column: 2;
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .estimate-overview {
      display: flex;
      flex-direction: column;
      gap: 4px;
      padding: 0 6px 8px;
      font-size: 0.82rem;
    }
    .estimate-overview-row {
      display: flex;
      gap: 10px;
    }
    .estimate-overview-side {
      font-weight: 600;
      min-width: 3.5em;
    }
    .link-btn {
      border: none;
      background: none;
      padding: 0;
      color: var(--primary-color);
      font: inherit;
      cursor: pointer;
      text-decoration: underline;
    }
    .tile-sublabel {
      font-size: 0.68rem;
      color: var(--secondary-text-color);
    }
    .estimate-dialog {
      box-sizing: border-box;
      width: min(92vw, 420px);
      border: none;
      border-radius: 16px;
      padding: 20px;
      background: var(--card-background-color, var(--primary-background-color));
      color: var(--primary-text-color);
      font-size: 0.9rem;
    }
    .estimate-dialog::backdrop {
      background: rgba(0, 0, 0, 0.5);
    }
    .estimate-dialog h2 {
      margin: 0 0 8px;
      font-size: 1.15rem;
      font-weight: 500;
    }
    .dialog-text,
    .dialog-detail {
      color: var(--secondary-text-color);
    }
    .dialog-detail {
      display: block;
      font-size: 0.8rem;
    }
    .dialog-choices {
      display: flex;
      flex-direction: column;
      gap: 8px;
      margin: 10px 0;
    }
    .dialog-choice,
    .dialog-check {
      display: flex;
      gap: 10px;
      align-items: flex-start;
      cursor: pointer;
    }
    .dialog-check {
      margin: 12px 0 4px;
    }
    .dialog-field {
      display: flex;
      flex-direction: column;
      gap: 4px;
      margin: 8px 0;
    }
    .dialog-field input {
      font: inherit;
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid var(--divider-color);
      background: var(--secondary-background-color);
      color: var(--primary-text-color);
    }
    .dialog-values {
      display: flex;
      flex-direction: column;
      gap: 4px;
      margin: 10px 0;
    }
    .dialog-value {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      gap: 12px;
    }
    .dialog-value-head {
      color: var(--secondary-text-color);
      font-size: 0.78rem;
    }
    .dialog-actions {
      display: flex;
      justify-content: flex-end;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 16px;
    }
    .dialog-order {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 12px;
    }
    .dialog-btn {
      font: inherit;
      padding: 8px 14px;
      border-radius: 999px;
      border: 1px solid var(--divider-color);
      background: none;
      color: var(--primary-color);
      cursor: pointer;
    }
    .dialog-btn.primary {
      background: var(--primary-color);
      border-color: var(--primary-color);
      color: var(--text-primary-color, #fff);
    }
    .dialog-btn.danger {
      color: var(--error-color);
      margin-right: auto;
    }
    .dialog-btn:disabled {
      opacity: 0.4;
      cursor: default;
    }
    .bed-frame-stop {
      stop-color: var(--secondary-text-color);
    }
    .bed-graphic-theme .bed-mattress-stop {
      stop-color: rgb(var(--rgb-primary-color, 33, 150, 243));
    }
    .bed-graphic-left .bed-mattress-stop,
    .dual-bed-left-stop {
      stop-color: rgb(var(--ab-side-left-rgb));
    }
    .bed-graphic-right .bed-mattress-stop,
    .dual-bed-right-stop {
      stop-color: rgb(var(--ab-side-right-rgb));
    }
    .bed-frame,
    .dual-bed-frame {
      fill: var(--secondary-text-color);
      opacity: .55;
      stroke: none;
    }
    .bed-side-layer {
      opacity: 0.86;
    }
    .bed-graphic-left .bed-side-layer,
    .bed-graphic-right .bed-side-layer {
      opacity: 0.66;
    }
    .bed-surface,
    .dual-bed-surface {
      stroke: var(--primary-text-color);
      stroke-opacity: .65;
      stroke-width: .7px;
      vector-effect: non-scaling-stroke;
    }
    .dual-bed-left-stop, .dual-bed-right-stop { stop-opacity: 1; }
    .bed-pillow,
    .dual-bed-pillow {
      opacity: 0.9;
    }
    .bed-panel {
      transition: transform 0.55s cubic-bezier(0.2, 0.7, 0.2, 1);
    }
    .bed-graphic-label {
      fill: var(--secondary-text-color);
      font-size: 11px;
      font-family: var(--ha-font-family-body, var(--primary-font-family, sans-serif));
    }
    .dual-graphic {
      padding-top: 8px;
    }
    .dual-bed-graphic {
      isolation: isolate;
    }
    .dual-bed-side {
      opacity: 0.66;
    }
    .dual-bed-panel {
      transition: transform 0.55s cubic-bezier(0.2, 0.7, 0.2, 1);
    }
    .dual-bed-side.is-moving {
      stroke-width: 1.5;
    }
    .dual-readouts {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
      width: min(100%, 350px);
      margin: -2px auto 2px;
    }
    .dual-readout {
      min-width: 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 3px;
      padding: 8px 10px;
      text-align: center;
    }
    .dual-side-name {
      display: flex;
      align-items: center;
      gap: 6px;
      color: var(--primary-text-color);
      font-size: 0.8rem;
      font-weight: 600;
    }
    .dual-swatch {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      flex: none;
    }
    .side-left .dual-swatch {
      background: rgb(var(--ab-side-left-rgb));
    }
    .side-right .dual-swatch {
      background: rgb(var(--ab-side-right-rgb));
    }
    .dual-position {
      overflow: hidden;
      color: var(--secondary-text-color);
      font-size: 0.72rem;
      line-height: 1.25;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dual-sync-row {
      box-sizing: border-box;
      width: min(100%, 350px);
      min-height: 52px;
      margin: 4px auto 2px;
      padding: 7px 9px;
      display: flex;
      align-items: center;
      gap: 8px;

      border-radius: 11px;

    }
    .dual-sync-row > ha-icon {
      flex: none;
      color: var(--secondary-text-color);
      --mdc-icon-size: 19px;
    }
    .dual-sync-label {
      min-width: 0;
      flex: 1;
      color: var(--primary-text-color);
      font-size: 0.78rem;
      font-weight: 600;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dual-sync-actions {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 4px;
      min-width: 148px;
      max-width: 52%;
      flex: none;
    }
    .dual-sync-btn {
      min-width: 0;
      height: 34px;
      padding: 0 9px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      background: var(--ab-control-surface);
      color: var(--primary-text-color);
      font: inherit;
      font-size: 0.74rem;
      font-weight: 500;
      cursor: pointer;
      transition: border-color 0.15s ease, background 0.15s ease, opacity 0.15s ease;
    }
    .dual-sync-btn:hover:not(:disabled),
    .dual-sync-btn:focus-visible {
      border-color: var(--primary-color);
    }
    .dual-sync-btn:disabled {
      cursor: default;
      opacity: 0.42;
    }
    .dual-sync-btn.is-active {
      opacity: 1;
      border-color: var(--primary-color);
      background: var(--secondary-background-color);
    }
    .dual-sync-btn span:last-child {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dual-sync-spinner {
      flex: none;
      color: var(--primary-color);
      --mdc-icon-size: 15px;
    }
    .dual-sync-error {
      box-sizing: border-box;
      width: min(100%, 350px);
      margin: 5px auto 2px;
      padding: 6px 9px;
      display: flex;
      align-items: center;
      gap: 6px;
      border-radius: 9px;
      background: color-mix(in srgb, var(--error-color) 12%, transparent);
      color: var(--error-color);
      font-size: 0.72rem;
    }
    .dual-sync-error ha-icon {
      flex: none;
      --mdc-icon-size: 16px;
    }



    .rows {
      display: flex;
      flex-direction: column;
      gap: var(--ab-gap);
    }
    .row {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      padding: 6px 0;
    }
    .row-label {
      display: flex;
      flex-direction: column;
      flex: 1;
      min-width: 90px;
    }
    .row-label .readout {
      color: var(--secondary-text-color);
      font-size: 0.82rem;
    }
    .position-label {
      border: 0;
      border-radius: 4px;
      padding: 0;
      background: transparent;
      color: inherit;
      font: inherit;
      text-align: start;
      cursor: pointer;
    }
    .position-label .readout {
      color: var(--primary-color);
      text-decoration: underline dotted;
      text-underline-offset: 3px;
    }
    .control-group { display: inline-flex; gap: 6px; }
    .cg-btn {
      box-sizing: border-box;
      width: 44px;
      height: 44px;
      border: 1px solid var(--ab-control-border);
      border-radius: 8px;
      background: var(--ab-control-surface);
      color: var(--primary-color);
      cursor: pointer;
      padding: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      --mdc-icon-size: 22px;
      transition: background 0.15s ease;
      /* Press-and-hold has to survive a slightly unsteady finger. Pointer
         capture and preventDefault() do not override the browser's touch
         gesture arbitration, so without this a small vertical drag starts
         scrolling the page, fires pointercancel and cuts the hold short. */
      touch-action: none;
    }
    .cg-btn:hover {
      background: var(--secondary-background-color);
    }
    .cg-btn:active {
      background: rgba(var(--rgb-primary-color, 33, 150, 243), 0.18);
    }
    .cg-btn[disabled] {
      color: var(--disabled-text-color);
      cursor: default;
    }
    /* A tap move starts on click, so a drag that begins on the arrow may
       scroll the page instead. */
    .cg-btn.tap {
      touch-action: manipulation;
    }
    .cg-btn.moving,
    .cg-btn.moving:hover {
      background: var(--primary-color);
      border-color: var(--primary-color);
      color: var(--text-primary-color, #fff);
    }
    .row-label .readout.moving {
      color: var(--primary-color);
    }
    .stop-all {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      width: 100%;
      margin-top: var(--ab-gap);
      padding: 10px;
      border-radius: 9px;
      cursor: pointer;
      background: var(--ab-control-surface);
      border: 1px solid var(--ab-control-border);
      color: var(--error-color);
      font-size: 0.9rem;
      font-weight: 500;
      --mdc-icon-size: 20px;
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .stop-all:hover {
      background: var(--secondary-background-color);
    }
    .stop-all:active,
    .stop-all[data-armed] {
      border-color: var(--error-color);
    }
    /* A tap move is running and waits for a tap to stop it. */
    .stop-all[data-armed] {
      background: color-mix(in srgb, var(--error-color) 12%, var(--ab-control-surface));
    }
    .tiles {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(80px, 1fr));
      gap: var(--ab-gap);
    }
    .tile {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 4px;
      justify-content: center;
      min-height: 64px;
      padding: 8px 6px;
      background: var(--ab-control-surface);
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      cursor: pointer;
      color: var(--primary-text-color);
      transition: background 0.15s ease, border-color 0.15s ease;
      -webkit-user-select: none;
      user-select: none;
      touch-action: manipulation;
    }
    /* A held tile is press-and-hold like the motor arrows: a small drag must
       not scroll the page and cancel the hold. */
    .stop-all.held,
    .tile.held {
      touch-action: none;
    }
    .tile:hover {
      background: var(--secondary-background-color);
    }
    .tile:active {
      border-color: var(--primary-color);
    }
    .tile .icon {
      color: var(--primary-color);
      --mdc-icon-size: 22px;
    }
    .tile.danger .icon {
      color: var(--error-color);
    }
    .tile.success .icon {
      color: var(--success-color, var(--state-active-color, #43a047));
    }
    .tile-label {
      font-size: 0.78rem;
      text-align: center;
      line-height: 1.2;
    }
    .audio-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--ab-gap);
      margin-bottom: var(--ab-gap);
    }
    .audio-buttons {
      display: flex;
      gap: 6px;
    }
    .tile.audio-button {
      width: 44px;
      min-height: 44px;
      padding: 0;
    }
    .audio-button:disabled {
      opacity: .45;
      cursor: default;
    }
    .audio-volume {
      flex: 1 1 8rem;
      min-width: 0;
      color: var(--primary-text-color);
    }
    .audio-volume-label {
      display: flex;
      justify-content: space-between;
      gap: 6px;
      font-size: 0.78rem;
    }
    .audio-volume-label [aria-hidden] {
      color: var(--secondary-text-color);
    }
    .audio-volume input {
      display: block;
      width: 100%;
      height: 24px;
      margin: 0;
      accent-color: var(--primary-color);
    }
    .audio-volume input:focus-visible {
      outline: 2px solid var(--primary-color);
      outline-offset: 2px;
    }
    .entity-row {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 8px 12px;
      background: var(--ab-control-surface);
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      cursor: pointer;
      margin-bottom: var(--ab-gap);
    }
    .entity-row .icon {
      color: var(--state-icon-color, var(--primary-color));
      --mdc-icon-size: 24px;
    }
    .combined-entity-row {
      cursor: default;
    }
    .combined-entity-row .icon.active {
      color: var(--state-light-active-color, var(--state-active-color, #ffc107));
    }
    .entity-row-text {
      display: flex;
      flex-direction: column;
      flex: 1;
    }
    .entity-row-details {
      display: flex;
      align-items: center;
      gap: 12px;
      flex: 1;
      min-width: 0;
      padding: 0;
      border: none;
      background: none;
      color: inherit;
      font: inherit;
      text-align: start;
      cursor: pointer;
    }
    .entity-row-text .secondary,
    .value {
      color: var(--secondary-text-color);
      font-size: 0.82rem;
    }
    .toggle {
      width: 42px;
      height: 24px;
      border-radius: 12px;
      border: none;
      background: var(--switch-unchecked-track-color, rgba(120, 120, 120, 0.4));
      position: relative;
      cursor: pointer;
      padding: 0;
      transition: background 0.2s ease;
      flex: none;
    }
    .toggle.on {
      background: var(--primary-color);
    }
    .toggle.mixed {
      background: rgba(var(--rgb-primary-color, 33, 150, 243), 0.55);
    }
    .toggle .knob {
      position: absolute;
      top: 2px;
      left: 2px;
      width: 20px;
      height: 20px;
      border-radius: 50%;
      background: var(--switch-unchecked-button-color, #fff);
      transition: transform 0.2s ease;
    }
    .toggle.on .knob {
      transform: translateX(18px);
    }
    .bluetooth-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--ab-gap);
    }
    .bluetooth-receiver {
      min-width: 0;
      display: grid;
      gap: var(--ab-gap);
    }
    .bluetooth-status {
      min-width: 0;
      width: 100%;
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 10px 12px;
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      background: var(--ab-control-surface);
      color: var(--primary-text-color);
      cursor: pointer;
      font: inherit;
      text-align: left;
    }
    .bluetooth-status ha-icon {
      --mdc-icon-size: 22px;
      flex: none;
    }
    .bluetooth-status.connected ha-icon {
      color: var(--success-color, var(--state-active-color, #43a047));
    }
    .bluetooth-status.connecting ha-icon {
      color: var(--warning-color, var(--state-active-color, #ff9800));
    }
    .bluetooth-status.idle ha-icon {
      color: var(--info-color, var(--secondary-text-color));
    }
    .bluetooth-status.disconnected ha-icon {
      color: var(--secondary-text-color);
    }
    .bluetooth-copy {
      min-width: 0;
      display: flex;
      flex-direction: column;
    }
    .bluetooth-detail {
      overflow: hidden;
      color: var(--secondary-text-color);
      font-size: 0.72rem;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .notice {
      padding: 24px 16px;
      text-align: center;
      color: var(--secondary-text-color);
    }
  `,A([ge({attribute:!1})],R.prototype,"hass",1),A([P()],R.prototype,"_config",2),A([P()],R.prototype,"_saveModeFor",2),A([P()],R.prototype,"_activePairedPane",2),A([P()],R.prototype,"_synchronizingTo",2),A([P()],R.prototype,"_synchronizationFailed",2),A([P()],R.prototype,"_estimateDialog",2),A([P()],R.prototype,"_savedEditFor",2),A([P()],R.prototype,"_tapRevision",2),A([P()],R.prototype,"_detailsOpen",2);Ve("adjustable-bed-card",R);console.info(`%c adjustable-bed-card %c ${Di} `,"color:white;background:#3f51b5;border-radius:3px 0 0 3px;padding:2px","color:#3f51b5;background:#e8eaf6;border-radius:0 3px 3px 0;padding:2px");export{R as AdjustableBedCard};
