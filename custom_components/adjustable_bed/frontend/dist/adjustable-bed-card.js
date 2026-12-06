/* adjustable-bed-card 5.1.0 — ships with the Adjustable Bed integration. Do not edit; build from frontend/src. */
var Mi=Object.defineProperty;var Ri=Object.getOwnPropertyDescriptor;var R=(s,o,e,t)=>{for(var i=t>1?void 0:t?Ri(o,e):o,n=s.length-1,r;n>=0;n--)(r=s[n])&&(i=(t?r(o,e,i):r(i))||i);return t&&i&&Mi(o,e,i),i};function He(s,o,e=s?.entities[o]?.device_id){let t=s?.states[o]?.attributes,i=t?.hold_lease_mode;if(i!=="stream"&&i!=="latched"||!e)return;let n=t?.hold_lease_motor,r=t?.bed_side;return{deviceId:e,...typeof n=="string"&&n?{motor:n}:{},...r==="left"||r==="right"||r==="both"?{side:r}:{}}}function L(s,o){return s.holdLease?s.heldControls?.[o]??s.heldControl?!!s.deviceId:!!(s.timedMove??s.holdLease.motor):!1}function Ai(s,o){return!!(s.heldControls?.[o]??s.heldControl)||L(s,o)}var Pi=3e4;function Rt(s,o){return!(s.heldControls?.[o]??s.heldControl)||L(s,o)}function At(s,o,e,t){if(o.heldControls?.[e]??o.heldControl)return Hi(s,o,e,t);if(!L(o,e)||!o.holdLease)return;let i=o.timedMove??{deviceId:o.holdLease.deviceId,motor:o.holdLease.motor,side:o.holdLease.side};return s?.callService("adjustable_bed","timed_move",{device_id:i.deviceId,...i.side?{side:i.side}:{},motor:i.motor,direction:e,duration_ms:750,hold_owner:t.owner,hold_generation:t.generation})}function Pt(s,o,e,t,i=!1){let n=o.heldControls?.[e]??o.heldControl,r=o.timedMove??o.holdLease,a=n?o.deviceId:r?.deviceId,l=n?o.holdLease?.side:r?.side;if(a)return s?.callService("adjustable_bed","stop_all",{device_id:a,...l==="left"||l==="right"||l==="both"?{side:l}:{},hold_owner:t.owner,hold_generation:t.generation,...i?{hold_cancelled:!0}:{}})}function Be(s,o){let e=s?.entities[o],t=s?.states[o]?.attributes,i=t?.hold_release_button_key;if(!(!e?.device_id||typeof i!="string"))return Object.values(s?.entities??{}).find(n=>{let r=s?.states[n.entity_id],a=r?.attributes.bed_side;return n.device_id===e.device_id&&n.entity_id.startsWith("button.")&&n.translation_key===i&&r!==void 0&&r.state!=="unavailable"&&(!a||!t?.bed_side||a===t.bed_side)})?.entity_id}function Ht(s,o){let e=s?.entities[o]?.device_id,t=s?.states[o]?.attributes;if(t?.requires_confirmation===!0)return;let i=t?.held_control,n=t?.hold_start_delay_ms,r=t?.hold_release_delay_ms;if(!e||typeof i!="string"||typeof n!="number"||!Number.isFinite(n)||n<0||typeof r!="number"||!Number.isFinite(r)||r<0)return;let a=Be(s,o),l=He(s,o,e);if(!(typeof t?.hold_release_button_key=="string"&&!a&&!l))return{...a?{releaseButton:a}:{},...l?{holdLease:l}:{},key:o,up:o,deviceId:e,holdEntityId:o,heldControl:{control:i,startDelayMs:n,releaseDelayMs:r,...t?.tap_before_hold===!0?{tapBeforeHold:!0}:{}}}}function Ze(s,o,e){if(o.timedMove)return s?.callService("adjustable_bed","timed_move",{device_id:o.timedMove.deviceId,...o.timedMove.side?{side:o.timedMove.side}:{},motor:o.timedMove.motor,direction:e,duration_ms:1e3});if(o.cover)return s?.callService("cover",e==="up"?"open_cover":"close_cover",{entity_id:o.cover});let t=e==="up"?o.up:o.down;return t?s?.callService("button","press",{entity_id:t}):void 0}function Hi(s,o,e,t){let i=o.heldControls?.[e]??o.heldControl;if(!i||!o.deviceId)return;let n=o.holdLease?.side??s?.states[o.holdEntityId??o.cover??""]?.attributes.bed_side,r={device_id:[o.deviceId],control:i.control,duration:750/1e3,hold_owner:t.owner,hold_generation:t.generation};return(n==="left"||n==="right"||n==="both")&&(r.side=n),s?.callService("adjustable_bed","hold_control",r)}function Bt(s,o,e){Ze(s,o,e)?.catch(()=>{})}function Lt(s,o,e,t){let i=()=>t(),n=()=>{e()&&t()};s.addEventListener("blur",i),o.addEventListener("visibilitychange",n);let r=!0;return()=>{r&&(r=!1,s.removeEventListener("blur",i),o.removeEventListener("visibilitychange",n))}}function Dt(s,o){let e=o[s]?.parent_device_id??o[s]?.via_device_id;return e&&o[e]?e:void 0}function Bi(s,o){return Object.values(o).some(e=>(e.parent_device_id??e.via_device_id)===s)}function Ae(s,o){let e=s.states[o]?.attributes,t=e?.bed_side??e?.side,i=t==="left"||t==="right"||t==="both"?t:void 0,n=s.entities[o]?.translation_key==="stop_both"?"both":void 0;if(!(i&&n&&i!==n))return i??n}function Mt(s,o){let e=s.entities[o];return e?.platform==="adjustable_bed"&&o.startsWith("button.")&&(e.translation_key==="stop"||e.translation_key==="stop_both")}function O(s,o){if(!s||!o)return;let e=s.entities[o]?.device_id;if(!e)return;let t=s.devices??{},i=Dt(e,t),n=Ae(s,o)??(!i&&Bi(e,t)?"both":void 0);return{deviceId:i&&n?i:e,side:n,physicalDeviceId:e,...i?{parentDeviceId:i}:{},...n==="both"?{physicalChildIds:Object.entries(t).filter(([,r])=>(r.parent_device_id??r.via_device_id)===e).map(([r])=>r)}:{}}}function he(s,o){return(s.parentDeviceId??s.deviceId)!==(o.parentDeviceId??o.deviceId)?!1:s.side==="both"||o.side==="both"?!0:s.side&&o.side?s.side===o.side:!s.physicalDeviceId||!o.physicalDeviceId||s.physicalDeviceId===o.physicalDeviceId}function Je(s,o){if(!s||!o)return[];let e=s.entities[o]?.device_id;if(!e)return[];let t=Ae(s,o);if(t==="left"||t==="right"){let c=t==="left"?"right":"left",u=Object.values(s.entities).filter(p=>p.entity_id!==o&&p.device_id===e&&Mt(s,p.entity_id)&&Ae(s,p.entity_id)===c);if(u.length===1)return[u[0].entity_id]}let i=s.devices??{},n=Dt(e,i);if(!n)return[];let r=Object.entries(i).filter(([,c])=>(c.parent_device_id??c.via_device_id)===n).map(([c])=>c);if(r.length!==2||!r.includes(e))return[];let a=r.find(c=>c!==e),l=Object.values(s.entities).filter(c=>{if(c.device_id!==a||!Mt(s,c.entity_id))return!1;let u=Ae(s,c.entity_id);return u!=="both"&&(u===void 0||u!==t)});return l.length===1?[l[0].entity_id]:[]}function Re(s){let o=s.holdEntityId??s.cover??s.up??s.down??"";return`${s.key}\0${o}`}var Pe=class{constructor(o,e={setTimeout:(t,i)=>globalThis.setTimeout(t,i),clearTimeout:t=>globalThis.clearTimeout(t)}){this.actions=o;this.timers=e;this._key=null;this._motor=null;this._scopeStops=[];this._remainingStops=[];this._stopTargetGenerations=new Map;this._keyboardKey=null;this._motorId=null;this._cover=null;this._stop=null;this._pointerId=null;this._generation=0;this._repeatBlocked=!1;this._tapDirection=null;this._leaseOwner=`card-${Math.random().toString(36).slice(2,12)}`;this._started=!1;this._releaseId=0;this._pendingReleases=new Map}get heldKey(){return this._key}start(o,e,t,i,n=i?[i]:[],r=[],a=null,l){if(this._key!==null)return;let c=Array.isArray(n)?n:[];this._target=Array.isArray(n)?l:n,this._flushPendingForTarget(i??o.cover??o.key),this._key=o.key,this._motor=Object.freeze({...o,...o.timedMove?{timedMove:Object.freeze({...o.timedMove})}:{}}),this._motorId=Re(o),this._cover=o.cover??null,this._stop=i??null,this._scopeStops=[...new Set([...c,...i?[i]:[],...o.cover?[o.cover]:[],...this._targetScope(this._target)])],this._remainingStops=[...new Set(r)],this.claimStopScope(this._scopeStops),this._pointerId=t,this._keyboardKey=a;let u=++this._generation;this._heldControl=o.heldControls?.[e]??o.heldControl,this._releaseButton=o.releaseButton;let p=this.actions.lease!==void 0&&Ai(o,e);if(this._heldControl){let g=this._heldControl.startDelayMs;g<=0?this._startHeldControl(this._motor,e,u,p):this._startTimer=this.timers.setTimeout(()=>this._startHeldControl(this._motor??o,e,u,p),g);return}this._started=!0,p?this._leaseHold(this._motor,e,u):this._repeat(this._motor,e,u)}get tapMoving(){return this._tapDirection!==null}tapDirection(o){return this._tapDirection!==null&&this._motorId===Re(o)?this._tapDirection:void 0}tap(o,e,t,i=t?[t]:[],n=[],r){if(this._tapDirection!==null){this.endTap();return}if(this._key!==null||(o.heldControls?.[e]??o.heldControl)&&!(this.actions.lease&&L(o,e))||(this._tapDirection=e,this.start(o,e,null,t,i,n,null,r),this._tapDirection===null))return;let l=this._generation;this._tapTimer=this.timers.setTimeout(()=>{l===this._generation&&this.endTap()},Pi),this.actions.changed?.()}endTap(){this._tapDirection!==null&&this._motor&&this.end(this._motor)}retireTap(){this._tapDirection!==null&&this._reset()}_targetScope(o){if(!o)return[];let e=o.side==="left"||o.side==="right"?[o.side]:["left","right"];return[...new Set([o.deviceId,...o.physicalDeviceId?[o.physicalDeviceId]:[],...o.physicalChildIds??[]])].flatMap(i=>e.map(n=>`target:${i}:${n}`))}claimStopScope(o,e){for(let t of new Set([...o,...this._targetScope(e)]))this._stopTargetGenerations.set(t,(this._stopTargetGenerations.get(t)??0)+1)}_startHeldControl(o,e,t,i){this._startTimer=void 0,!(t!==this._generation||this._motorId!==Re(o))&&(this._started=!0,i&&this._leaseHold(o,e,t))}_leaseHold(o,e,t){let i={owner:this._leaseOwner,generation:t},n=L(o,e),r=(o.heldControls?.[e]??o.heldControl)?.scopedRelease===!0;this._leasedRelease=n||r?{motor:o,direction:e,call:i}:void 0;let a=!0,l=()=>{a=!1,t===this._generation&&(this._renewTimer!==void 0&&(this.timers.clearTimeout(this._renewTimer),this._renewTimer=void 0),this.retireTap())},c=()=>{l(),!n&&t===this._generation&&this._reset()},u=this.actions.lease?.(o,e,i,!0);if(!u||(u.then(c,c),r))return;let p=()=>{this._renewTimer=void 0,!(!a||t!==this._generation||this._repeatBlocked)&&(this.actions.lease?.(o,e,i)?.catch(l),this._renewTimer=this.timers.setTimeout(p,250))};this._renewTimer=this.timers.setTimeout(p,250)}async _repeat(o,e,t){let i=this._motor;if(i)try{for(;t===this._generation&&!this._repeatBlocked;){let n=this.actions.pulse(i,e);if(!n)return;this._pulseInFlight=n;try{await n}finally{this._pulseInFlight===n&&(this._pulseInFlight=void 0)}}}catch{}finally{t===this._generation&&this.retireTap()}}_targetKey(o=this._stop??void 0,e=this._cover??void 0){return o??e??this._key??""}_release(o,e=!1){return o.lease&&this.actions.releaseLease?(this.actions.releaseLease(o.lease.motor,o.lease.direction,o.lease.call,e),o.cover??o.stopEntityId??o.releaseButton):o.releaseButton?e?(this.actions.cancelHold?this.actions.cancelHold(o.releaseButton):this.actions.stopBed(o.stopEntityId),o.releaseButton):(this.actions.stopBed(o.releaseButton),o.releaseButton):o.cover?(this.actions.stopCover(o.cover,o.stopEntityId),o.cover):(this.actions.stopBed(o.stopEntityId),o.stopEntityId)}_scheduleRelease(){let o={id:++this._releaseId,lease:this._leasedRelease,releaseButton:this._releaseButton,motorKey:this._key??"",targetKey:this._targetKey(),target:this._target,cover:this._cover??void 0,stopEntityId:this._stop??void 0,scopeGenerations:new Map(this._scopeStops.map(t=>[t,this._stopTargetGenerations.get(t)??0]))};this._pendingReleases.set(o.id,o);let e=this._heldControl?.releaseDelayMs??0;if(e<=0){this._runRelease(o);return}o.timer=this.timers.setTimeout(()=>this._runRelease(o),e)}_runRelease(o,e=!1){if(this._pendingReleases.delete(o.id)&&(o.timer!==void 0&&this.timers.clearTimeout(o.timer),[...o.scopeGenerations].every(([t,i])=>this._stopTargetGenerations.get(t)===i)))return this._release(o,e)}_flushPendingForTarget(o){let e=new Set;for(let t of[...this._pendingReleases.values()]){let i=t.targetKey;i===o&&(this._runRelease(t),e.add(i))}return e}_flushAllReleases(o){let e=new Set;for(let t of[...this._pendingReleases.values()]){let i=t.targetKey;i===o?(this._pendingReleases.delete(t.id),t.timer!==void 0&&this.timers.clearTimeout(t.timer)):(this._runRelease(t),e.add(i))}return e}_targetsOverlap(o,e,t,i){return t!==void 0&&o===t?!0:!!e&&!!i&&he(e,i)}_discardReleasesOverlapping(o,e){let t=!1;for(let i of[...this._pendingReleases.values()])!i.scopeGenerations.has(o)&&!this._targetsOverlap(i.targetKey,i.target,o,e)||(this._pendingReleases.delete(i.id),i.timer!==void 0&&this.timers.clearTimeout(i.timer),i.target?.side==="both"&&[...i.scopeGenerations].every(([n,r])=>this._stopTargetGenerations.get(n)===r)&&(t=!0));return t}_discardAllReleases(){for(let o of this._pendingReleases.values())o.timer!==void 0&&this.timers.clearTimeout(o.timer);this._pendingReleases.clear()}endFromPointer(o,e,t,i,n=!1){this._pointerId===null||e!==this._pointerId||t&&(i!==void 0&&this._stop!==i||this.end(o,i,n))}endActiveFromPointer(o,e,t=!1){!this._motor||this._pointerId===null||this.endFromPointer(this._motor,o,e,void 0,t)}endKeyboard(o,e,t,i=!1){this._pointerId!==null||this._tapDirection!==null||!this._motor||o&&!this._ownsRelease(o,e)||e!==void 0&&this._stop!==e||t!==void 0&&this._keyboardKey!==null&&this._keyboardKey!==t||this.end(this._motor,e,i)}end(o,e,t=!1){if(!this._ownsRelease(o,e))return;let i=this._started,n=this._heldControl!==void 0,r=!i&&!t&&this._heldControl?.tapBeforeHold?this._motor:null,a={lease:this._leasedRelease,releaseButton:this._releaseButton,cover:this._cover??void 0,stopEntityId:this._stop??void 0};i&&n&&(t&&a.releaseButton?this._release(a,!0):this._scheduleRelease()),this._reset(),r&&this.actions.pulse(r,"up")?.catch(()=>{}),!(!i||n)&&this._release(a,t)}_ownsRelease(o,e){return this._key!==o.key?!1:e===void 0?this._motorId===Re(o):this._stop===e}cancel(o,e=!1){if(!o)return!1;let t=this._key===o.key;t&&this._reset();let i=!1;if(e)for(let n of[...this._pendingReleases.values()])n.motorKey===o.key&&(this._pendingReleases.delete(n.id),n.timer!==void 0&&this.timers.clearTimeout(n.timer),i=!0);return t||i}stopCover(o,e,t,i,n=[]){let r=o.cover;if(!r)return;let a=e!==void 0&&e.side!=="both",l=new Set,c=new Map,u,p=v=>{for(let k of v)k!==i&&(l.add(k),c.set(k,this._stopTargetGenerations.get(k)??0))};if(this._key!==null&&(t==="side"||this._key===o.key)&&(r===this._cover||i!==void 0&&this._scopeStops.includes(i)||this._targetsOverlap(this._targetKey(),this._target,r,e))){let v=this._target?.side==="both"&&a||i!==void 0&&this._remainingStops.includes(i);this._started&&v&&(i&&p(this._remainingStops),this._heldControl&&p(n)),u=this._pulseInFlight,v&&!this._heldControl&&l.size===0?this._repeatBlocked=!0:this._reset()}for(let v of[...this._pendingReleases.values()]){let k=v.target?.side==="both"&&v.target.deviceId===e?.deviceId&&(e?.side==="left"||e?.side==="right");t!=="side"&&k||t!=="side"&&v.motorKey!==o.key||!(v.cover===r||i!==void 0&&v.scopeGenerations.has(i)||this._targetsOverlap(v.targetKey,v.target,r,e))||(this._pendingReleases.delete(v.id),v.timer!==void 0&&this.timers.clearTimeout(v.timer),a&&v.target?.side==="both"&&[...v.scopeGenerations].every(([y,E])=>this._stopTargetGenerations.get(y)===E)&&p(n))}let g=this._key!==null?this._stop:null,b=()=>{for(let v of l)v!==g&&(this._stopTargetGenerations.get(v)??0)===c.get(v)&&this.actions.stopBed(v)};u?u.then(b,b):b()}stopAll(o,e,t,i=[]){let n=o??this._stop??void 0,r=this._key!==null&&this._started?{releaseButton:this._releaseButton,cover:this._cover??void 0,stopEntityId:this._stop??void 0}:void 0,a=typeof t=="object"?t:void 0,l=typeof t=="string"?t:void 0,c=[...new Set([...Array.isArray(e)?e:n?[n]:this._scopeStops,...this._targetScope(a),...n?[n]:[]])],u=e===!0&&!a,p=l===void 0||l===this._key||n===this._cover,g=this._key!==null&&p&&(u||c.length===0||this._scopeStops.some(E=>c.includes(E))||this._targetsOverlap(this._targetKey(),this._target,n,a)),b=!1;o!==void 0&&(u?this._discardAllReleases():b=this._discardReleasesOverlapping(o,a)),b||=g&&this._started&&this._heldControl!==void 0&&this._target?.side==="both";let v=[...new Set([...g&&this._started?this._remainingStops:[],...b?i:[]])].filter(E=>!c.includes(E)&&E!==this._stop),k=g?this._pulseInFlight:void 0,y=new Map(v.map(E=>[E,this._stopTargetGenerations.get(E)??0]));if(g&&this._reset(),o===void 0){let E=this._flushAllReleases(),T=r?.stopEntityId??r?.cover;r&&(T===void 0||!E.has(T))?this._release(r):!r&&E.size===0&&this.actions.stopBed(n)}else this.actions.stopBed(o);if(v.length>0){let E=()=>{for(let T of v)(this._stopTargetGenerations.get(T)??0)===y.get(T)&&this.actions.stopBed(T)};k?k.then(E,E):E()}}abandon(){let o=this._key===null?null:{lease:this._leasedRelease,releaseButton:this._releaseButton,cover:this._cover??void 0,stopEntityId:this._stop??void 0},e=this._started;this._reset();let t=new Set,i=n=>{n!==void 0&&t.add(n)};o&&e&&i(this._release(o,!0));for(let n of[...this._pendingReleases.values()])i(this._runRelease(n,!0));return[...t]}releaseOnFocusLoss(){this.abandon()}cancelForStopScope(o){let e=!1;for(let t of[...this._pendingReleases.values()])o.includes(t.targetKey)&&(this._pendingReleases.delete(t.id),t.timer!==void 0&&this.timers.clearTimeout(t.timer),e=!0);return this._key!==null&&this._scopeStops.some(t=>o.includes(t))&&(this._reset(),e=!0),e}_reset(){this._startTimer!==void 0&&this.timers.clearTimeout(this._startTimer),this._startTimer=void 0,this._renewTimer!==void 0&&this.timers.clearTimeout(this._renewTimer),this._renewTimer=void 0,this._tapTimer!==void 0&&this.timers.clearTimeout(this._tapTimer),this._tapTimer=void 0;let o=this._tapDirection!==null;this._tapDirection=null,this._key=null,this._motor=null,this._scopeStops=[],this._remainingStops=[],this._keyboardKey=null,this._pulseInFlight=void 0,this._motorId=null,this._cover=null,this._stop=null,this._target=void 0,this._pointerId=null,this._repeatBlocked=!1,this._started=!1,this._heldControl=void 0,this._releaseButton=void 0,this._leasedRelease=void 0,this._generation++,o&&this.actions.changed?.()}};function Ot(s,o,e){let t=()=>{s.abandon()},i=()=>{o.visibilityState==="hidden"&&t()};return o.addEventListener("visibilitychange",i),e.addEventListener("pagehide",t),()=>{o.removeEventListener("visibilitychange",i),e.removeEventListener("pagehide",t)}}function pe(s,o,e,t,i){s.stopAll(o,e??(o?[o]:void 0),t??O(i,o),Je(i,o))}function j(s,o){let e=o?s?.devices[o]:void 0;return(e?.name_by_user||e?.name)?.trim()||void 0}function S(s,o,e=o){let t=s?.states[o];return(t?s.formatEntityName(t,{type:"entity"}):s?.entities[o]?.name)||e}function jt(s,o){if(!o||s.length<=o.length||!s.toLowerCase().startsWith(o.toLowerCase()))return s;let e=s.slice(o.length);return/^[\s\-·:,]/.test(e)&&e.replace(/^[\s\-·:,]+/,"")||s}var z="adjustable_bed",N=["graphic","motors","firmness","presets","saved_positions","memory","lighting","massage","utility","climate","connection"],zt=["back","legs","back_legs","head","feet","langjue_foot","lumbar","pillow","langjue_head_tilt","lumbar_upper","lumbar_lower","neck","tilt","hip","bed_height","stand","lift","rotate","stair"],Nt=["preset_flat","preset_zero_g","preset_anti_snore","preset_tv","preset_lounge","preset_reading","preset_swing","preset_incline","preset_both_up","preset_yoga"],Qe=s=>s.split(".",1)[0],Ft=s=>s.translation_key??"";function Li(s,o){let e=s.states[o]?.attributes,t=e?.card_section;if(typeof t!="string")return;let{card_role:i,card_motor:n,card_slot:r}=e;return{section:t,...typeof i=="string"?{role:i}:{},...typeof n=="string"?{motor:n}:{},...typeof r=="number"?{slot:r}:{}}}var Gt=(s,o)=>s.states[o]?.attributes.bed_side??s.states[o]?.attributes.side;function Di(){return{motors:[],firmness:[],presets:[],presetSaves:[],memory:[],lights:{},massage:{buttons:[],numbers:[]},climate:{entities:[],selects:[],numbers:[]},utility:[],utilityStates:[]}}function H(s,o,e){let t=Di();if(!o||!s?.entities)return t;let i=()=>t.lights.mood??={selects:[],numbers:[]},n=Object.values(s.entities).filter(_=>_.device_id===o&&_.platform===z),r=new Map,a=_=>{let m=r.get(_);return m||(m={key:_},r.set(_,m)),m},l=(_,m,$,x)=>{let w=a(m);w[$]=_;let C=He(s,_,x??o);C&&(w.holdLease=C);let M=s.states[_]?.attributes,Y=M?.held_control,K=M?.hold_start_delay_ms,B=M?.hold_release_delay_ms,U=typeof M?.hold_release_button_key=="string",V=Be(s,_);C&&V&&(w.releaseButton=V),typeof Y=="string"&&typeof K=="number"&&Number.isFinite(K)&&K>=0&&typeof B=="number"&&Number.isFinite(B)&&B>=0&&x&&(!U||V||C)&&M?.requires_confirmation!==!0&&(w.deviceId=x,w.holdEntityId=_,V&&(w.releaseButton=V),w.heldControls={...w.heldControls,[$]:{control:Y,startDelayMs:K,releaseDelayMs:B}});let Me=M?.paired_hold_motor;M?.timed_move!==!1&&(Me==="back"||Me==="legs"||Me==="lumbar")?w.timedMove={deviceId:o,motor:Me,...M?.paired_hold_side==="both"?{side:"both"}:{}}:(m==="back"||m==="legs"||m==="lumbar")&&typeof Y=="string"&&!U&&M?.timed_move!==!1&&(w.timedMove={deviceId:o,motor:m,...M?.bed_side==="both"?{side:"both"}:{}})},c=(_,m,$)=>{let x=a(m);x.cover=_;let w=s.states[_]?.attributes,C=w?.held_control_up,M=w?.held_control_down,Y=Be(s,_);Y&&(x.releaseButton=Y);let K=He(s,_,$);if(K&&(x.holdLease=K),(w?.held_stop_scope==="motor"||w?.held_stop_scope==="side")&&(x.coverStopScope=w.held_stop_scope),typeof C=="string"&&typeof M=="string"&&(typeof w?.hold_release_button_key!="string"||Y||K)){w?.timed_move!==!1&&(m==="back"||m==="legs"||m==="lumbar")&&(x.timedMove={deviceId:o,motor:m});let B=w?.hold_start_delay_ms,U=w?.hold_release_delay_ms;if((w?.held_stop_scope==="motor"||w?.held_stop_scope==="side")&&$&&typeof B=="number"&&Number.isFinite(B)&&B>=0&&typeof U=="number"&&Number.isFinite(U)&&U>=0){x.deviceId=$,x.holdEntityId=_;let V=w.hold_scoped_release===!0?{scopedRelease:!0}:{};x.heldControls={up:{control:C,startDelayMs:B,releaseDelayMs:U,...V},down:{control:M,startDelayMs:B,releaseDelayMs:U,...V}}}}},u=new Map,p=_=>{let m=u.get(_);return m||(m={slot:_},u.set(_,m)),m},g=t.lights,b=(_,m,$)=>_===void 0?m:m<_?($(_),m):($(m),_),v=(_,m)=>{m==="switch"?(g.switches??=[]).push(_):m==="number"?(g.numbers??=[]).push(_):m==="button"?(g.buttons??=[]).push(_):(g.states??=[]).push(_)},k=(_,m)=>(g[_]=b(g[_],m,$=>v($,Qe($))),g[_]===m),y=(_,m)=>{m==="button"?t.massage.buttons.push(_):m==="number"?t.massage.numbers.push(_):m==="select"?(t.massage.selects??=[]).push(_):m==="switch"?(t.massage.switches??=[]).push(_):(t.massage.states??=[]).push(_)},E=(_,m)=>{m==="number"?(t.utilityNumbers??=[]).push(_):m==="select"?(t.utilitySelects??=[]).push(_):m==="sensor"||m==="binary_sensor"?(t.utilityStates??=[]).push(_):m==="switch"?(t.utilitySwitches??=[]).push(_):t.utility.push(_)},T=[],oe=[];for(let _ of n){let m=_.entity_id,$=Li(s,m);if(!$||$.section==="hidden"||_.hidden&&!($.section==="motors"&&$.role==="stop")||e&&Gt(s,m)!==e)continue;let x=Qe(m),{role:w}=$;switch($.section){case"motors":if(w==="stop")t.stop=b(t.stop,m,C=>(t.extraStops??=[]).push(C));else if(x==="switch"||x==="select"){let C=x==="switch"?"synchro":"controlSide";t[C]=b(t[C],m,M=>(t.motorExtras??=[]).push(M))}else{if($.motor===void 0)break;x==="cover"?c(m,$.motor,_.device_id):w==="up"||w==="down"?l(m,$.motor,w,_.device_id):w==="reference"?a($.motor).reference=m:w==="estimate"?a($.motor).estimate=m:x==="sensor"&&w!=="position"?a($.motor).angle=m:a($.motor).position=m}break;case"firmness":t.firmness.push(m);break;case"presets":(w==="save"?oe:T).push({key:Ft(_),id:m});break;case"memory":if($.slot===void 0)break;w==="save"?p($.slot).save=m:p($.slot).goto=m;break;case"saved_positions":x==="button"&&w==="match"?(t.matchSides??=[]).push(m):x==="button"?t.estimateRemote=m:t.savedPositions=m;break;case"connection":w==="connect"?t.connect=m:w==="disconnect"?t.disconnect=m:t.connectivity=m;break;case"lighting":switch(w){case"state":k("state",m);break;case"level":k("level",m);break;case"toggle":k("toggle",m);break;case"cycle":k("cycle",m);break;case"timer":k("timer",m);break;case"timer_minutes":k("timerMinutes",m)&&(g.timerAppliesImmediately=!0);break;case"pending_timer_minutes":k("timerMinutes",m)&&(g.timerAppliesImmediately=!1);break;case"timer_toggle":k("timerToggle",m);break;case"mood_toggle":i().toggle=b(i().toggle,m,C=>(i().buttons??=[]).push(C));break;case"mood":x==="select"?i().selects.push(m):x==="number"?i().numbers.push(m):(i().buttons??=[]).push(m);break;default:x==="light"?k("light",m):x==="switch"&&Ft(_)==="under_bed_lights"?k("switch",m):x==="binary_sensor"?k("state",m):x==="select"?k("timer",m):v(m,x)}break;case"massage":w==="timer"&&x!=="button"?t.massage.timer=b(t.massage.timer,m,C=>y(C,Qe(C))):y(m,x);break;case"climate":x==="select"?t.climate.selects.push(m):x==="number"?t.climate.numbers.push(m):t.climate.entities.push(m);break;case"utility":E(m,x);break}}let Ye=[...r.keys()],Ci=[...zt.filter(_=>r.has(_)),...Ye.filter(_=>!zt.includes(_)).sort()];t.motors=Ci.map(_=>r.get(_)).filter(_=>_.cover||_.up||_.down||_.angle||_.position),!g.light&&!g.switch&&g.switches?.length===1&&(g.switch=g.switches[0],g.switches=void 0);let Tt=_=>{let m=Nt.indexOf(_);return m<0?Nt.length:m},Ct=_=>_.sort((m,$)=>Tt(m.key)-Tt($.key)||(m.key<$.key?-1:m.key>$.key?1:0)||(m.id<$.id?-1:m.id>$.id?1:0)).map(m=>m.id);return t.presets=Ct(T),t.presetSaves=Ct(oe),t.matchSides?.sort(),t.memory=[...u.values()].filter(_=>_.goto||_.save).sort((_,m)=>_.slot-m.slot),t}function Le(s,o){return!o||!s?.entities?!1:Object.values(s.entities).some(e=>e.device_id===o&&e.platform===z&&s.states[e.entity_id]?.attributes.bed_side==="both")}function ue(s,o){if(!o||!s?.devices)return[];let e=i=>(j(s,i)??i).toLowerCase(),t=i=>{for(let n of Object.values(s.entities??{})){if(n.device_id!==i||n.platform!=="adjustable_bed")continue;let r=Gt(s,n.entity_id);if(r==="left")return 0;if(r==="right")return 1}return 2};return Object.values(s.devices).filter(i=>(i.parent_device_id??i.via_device_id)===o).map(i=>i.id).sort((i,n)=>t(i)-t(n)||e(i).localeCompare(e(n)))}function De(s,o){if(!o||!s?.devices)return o;let e=s.devices[o]?.parent_device_id??s.devices[o]?.via_device_id;return e&&s.devices[e]&&ue(s,e).length?e:o}function W(s){let o=s.lights;return s.motors.length===0&&!s.synchro&&!s.controlSide&&s.firmness.length===0&&s.presets.length===0&&s.presetSaves.length===0&&s.memory.length===0&&!s.stop&&!s.extraStops?.length&&!s.motorExtras?.length&&!s.connect&&!s.disconnect&&!s.connectivity&&!me(o)&&!o.state&&s.massage.buttons.length===0&&s.massage.numbers.length===0&&!s.massage.selects?.length&&!s.massage.states?.length&&!s.massage.switches?.length&&!s.massage.timer&&s.climate.entities.length===0&&s.climate.selects.length===0&&s.climate.numbers.length===0&&s.utility.length===0&&!s.utilityNumbers?.length&&!s.utilitySelects?.length&&!s.utilityStates?.length&&!s.utilitySwitches?.length&&!s.savedPositions}function me(s){return!!(s.light||s.switch||s.switches?.length||s.level||s.toggle||s.numbers?.length||s.buttons?.length||s.states?.length||s.cycle||s.timer||s.timerMinutes||s.timerToggle||s.mood?.toggle||s.mood?.selects.length||s.mood?.numbers.length||s.mood?.buttons?.length)}function se(s,o){for(let e of s.motors)e.cover||(e.nameFrom=o.flatMap(t=>t.motors).find(t=>t.key===e.key&&t.cover)?.cover)}var It={"action.on":"On","action.off":"Off","action.close":"Close","action.confirm":"{action}? This replaces the saved preset.","action.confirm_send":"Send {action} to the bed?","editor.open_dialog":"Open full card in a dialog","editor.show_percentage_graphic":"Draw percentage positions (schematic)","editor.show_lumbar_graphic":"Show a separate lumbar section","editor.show_graphic_labels":"Show labels beneath the graphic","section.position":"Position","section.firmness":"Firmness","section.presets":"Presets","section.memory":"Memory","section.lighting":"Lighting","lighting.floor":"Floor light","lighting.mood":"Mood light","lighting.timer_pending":"Timer changes apply with the next floor-light command.","section.massage":"Massage","section.utility":"Utility","section.climate":"Climate","section.connection":"Connection","section.bluetooth":"Bluetooth","action.stop":"Stop","action.stop_all":"Stop all","tap.moving_up":"Moving up \xB7 tap to stop","tap.moving_down":"Moving down \xB7 tap to stop","motor.tv_lift":"TV lift","motor.back":"Back","motor.legs":"Legs","motor.head":"Head","motor.feet":"Feet","motor.lumbar":"Lumbar","motor.pillow":"Pillow","motor.neck":"Neck","motor.tilt":"Tilt","motor.hip":"Hip","motor.bed_height":"Bed height","motor.stair":"Stair","motor.head_feet":"Head + feet","motor.both":"Back and legs","motor.all_motors":"All motors","motor.waist":"Waist","motor.head_tilt":"Head tilt","motor.headrest":"Headrest","motor.mid_body":"Mid-body","motor.t_flat":"T-flat","motor.main_motor":"Main motor","motor.storage_lift":"Storage lift","motor.extra":"Extra motor","motor.upper_section":"Upper section","motor.lower_section":"Lower section","motor.lounge":"Lounge","motor.zero_gravity":"Zero gravity","motor.lumbar_pillow":"Lumbar and pillow","motor.pillow_lumbar_tilt":"Pillow and lumbar tilt","motor.pillow_2":"Pillow 2","motor.motor_1":"Motor 1","motor.motor_2":"Motor 2","motor.motor_3":"Motor 3","motor.motor_4":"Motor 4","motor.motor_5":"Motor 5","motor.motor_6":"Motor 6","motor.motor_7":"Motor 7","motor.motors_1_2":"Motors 1 and 2","motor.motors_2_3":"Motors 2 and 3","motor.motors_3_4":"Motors 3 and 4","motor.control_1":"Control 1","motor.control_2":"Control 2","motor.control_3":"Control 3","motor.control_4":"Control 4","motor.control_5":"Control 5","status.connected":"Connected","status.connecting":"Connecting","status.idle":"Idle, reconnects when needed","status.disconnected":"Disconnected","memory.set":"Save\u2026","memory.cancel":"Cancel","memory.set_hint":"Tap a position to store the bed's current position there.","card.default_name":"Adjustable Bed","card.no_device":"Select a bed device in the card settings.","card.device_missing":"This bed is no longer in Home Assistant. Pick the bed again in the card settings.","card.no_entities":"This device exposes no bed controls yet. Connect the bed and try again.","editor.device_id":"Bed device","editor.name":"Card title (optional)","editor.sections":"Sections","editor.memory_group":"Memory options","editor.show_graphic":"Bed angle graphic","editor.show_motors":"Position controls","editor.show_firmness":"Firmness","editor.show_presets":"Presets","editor.move_up":"Move up","editor.move_down":"Move down","editor.show_memory":"Memory","editor.memory_save":"Allow saving positions","editor.memory_slots":"Memory positions shown","editor.motors_group":"Motors","editor.tap_to_move":"Tap to start and stop movement","editor.tap_to_move_hint":"Tap an arrow to start. Tap any arrow or Stop to end. Movement stops by itself after at most 30 seconds.","editor.show_lighting":"Lighting","editor.show_massage":"Massage","editor.show_climate":"Climate","editor.show_connection":"Connection controls","card.both_sides":"Both sides","card.left_side":"Left","card.right_side":"Right","combined.lights":"Both under-bed lights","combined.on":"On","combined.off":"Off","combined.mixed":"One side on","sync.label":"Match both to","sync.incomplete":"Some positions could not be synchronized.","compact.open":"Open full bed view","compact.target":"Side","compact.target_missing":"Choose an available action target in the card settings.","compact.no_position":"Position feedback unavailable","editor.layout":"Layout","editor.layout_full":"Full card","editor.layout_compact":"Compact card","editor.recipe_hint":"Apply a compact starting point, then customize the options below.","editor.recipe_glance":"Glance only","editor.recipe_quick":"Quick actions","editor.recipe_controls":"Compact controls","editor.compact_appearance":"Compact appearance","editor.compact_controls":"Compact controls","editor.compact_actions":"Quick actions and order","editor.compact_actions_hint":"Choose presets or memory recalls. Only actions supported by the selected side appear. Stop is added automatically.","editor.compact_stop_hint":"Stop remains available with movement controls and stops movement started by this card, including after changing sides.","editor.actions_auto":"Automatic favourites","editor.compact_labels":"Side readouts","editor.labels_angles":"Names and positions","editor.labels_names":"Names only","editor.labels_none":"None","editor.show_header":"Title","editor.show_side_selector":"Side selector","editor.default_target":"Side to control","editor.animate":"Animate position changes","editor.navigation_path":"Full view path (optional)","editor.show_utility":"Utility","editor.compact_connection":"Connection status","card.both":"Both","section.saved_positions":"Saved positions","editor.show_saved_positions":"Saved positions","estimate.readout":"\u2248 {percent}%","estimate.readout_was":"Was \u2248 {percent}%","estimate.unknown":"Unknown","estimate.not_calibrated":"Not calibrated","estimate.chip_estimated":"Estimated","estimate.chip_unconfirmed":"Unconfirmed","estimate.chip_unknown":"Unknown","estimate.alert_calibrate":"Estimated positions are on but not calibrated yet.","estimate.calibrate_now":"Calibrate now","estimate.alert_unconfirmed":"Position unconfirmed after restart. Last estimate: {values}. Saved positions are paused until you confirm.","estimate.alert_unknown":"Position unknown: {reason}. Saved positions are paused until you set the reference.","estimate.reason_not_referenced":"no reference is set yet","estimate.reason_restart":"Home Assistant restarted","estimate.reason_failed_move":"a movement failed","estimate.reason_untracked_move":"the bed moved in a way that is not timed","estimate.reason_hardware_preset":"a hardware preset or memory moved the bed","estimate.reason_remote":"you reported using the remote","estimate.reason_connection_lost":"the connection dropped during a movement","estimate.unchanged":"It hasn't moved","estimate.set_reference":"Set reference\u2026","estimate.edit":"Edit","estimate.done":"Done","estimate.edit_hint":"Tap a position to rename, move, update or delete it.","estimate.save":"Save\u2026","estimate.footer":"Estimated from movement time. Remote use is not seen.","estimate.scope_both":"Both sides","estimate.scope_left":"Left only","estimate.scope_right":"Right only","estimate.recalled":"Moved to {name} (estimated)","estimate.ref_title":"Set reference","estimate.ref_text":"Choose how to get a known position. The bed never moves on its own to recover.","estimate.ref_lowering":"The lowering has finished. Check that the motors are fully lowered, then confirm.","estimate.ref_flat":"Fully lowered now","estimate.ref_flat_detail":"{motors} are fully down. Sets them to 0%.","estimate.ref_lower":"Lower fully, then I confirm","estimate.ref_lower_detail":"Moves down for the full travel time plus a margin. You confirm it is fully lowered afterwards.","estimate.ref_only":"Only the {motor}","estimate.ref_only_detail":"The other motors keep their estimate.","estimate.ref_lower_start":"Lower","estimate.ref_confirm":"Confirm fully lowered","estimate.save_title":"Save current position","estimate.name":"Name","estimate.create_button":"Also create a button entity","estimate.create_button_detail":"For automations and voice.","estimate.save_note":"Recall moves each motor for the calculated time. Expect a few percent difference.","estimate.save_confirm":"Save","estimate.edit_title":'Edit "{name}"',"estimate.saved":"Saved","estimate.now":"Now","estimate.update_blocked":'"Update to current" needs every side it covers confirmed. Set a reference first.',"estimate.delete":"Delete","estimate.update":"Update to current","estimate.move_earlier":"Move earlier","estimate.move_later":"Move later","estimate.ref_lowering_running":"The bed is lowering past its full travel time. Wait until it has stopped, or press Stop.","editor.configure_dialog":"Configure dialog full card","editor.dialog_configuration":"Dialog full card","editor.dialog_configuration_hint":"These full-card settings apply only inside the dialog. The compact card keeps its own settings.","editor.back_to_compact":"Back to compact configuration","compact.target_fixed":"Controls: {side}","estimate.ref_flat_detail_one":"{motors} is fully down. Sets it to 0%.","action.motor_up":"{motor} up","action.motor_down":"{motor} down","action.motor_stop":"Stop {motor}","card.memory_slot":"Memory {slot}","card.picker_name":"Adjustable Bed Card","card.picker_description":"Control an adjustable bed: position, presets, memory, lighting and massage.","editor.graphic_group":"Bed graphic"};var Kt={"action.on":"P\xE5","action.off":"Av","action.close":"Lukk","action.confirm":"{action}? Dette erstatter den lagrede posisjonen.","action.confirm_send":"Vil du sende {action} til sengen?","editor.open_dialog":"\xC5pne hele kortet i en dialog","editor.show_percentage_graphic":"Vis prosentposisjoner (skjematisk)","editor.show_lumbar_graphic":"Vis en egen korsryggseksjon","editor.show_graphic_labels":"Vis etiketter under grafikken","section.position":"Posisjon","section.firmness":"Fasthet","section.presets":"Forh\xE5ndsvalg","section.memory":"Minne","section.lighting":"Belysning","lighting.floor":"Gulvbelysning","lighting.mood":"Stemningslys","lighting.timer_pending":"Timerendringer brukes ved neste kommando for gulvbelysningen.","section.massage":"Massasje","section.utility":"Verkt\xF8y","section.climate":"Klima","section.connection":"Tilkobling","section.bluetooth":"Bluetooth","action.stop":"Stopp","action.stop_all":"Stopp alt","tap.moving_up":"Beveger seg opp \xB7 trykk for \xE5 stoppe","tap.moving_down":"Beveger seg ned \xB7 trykk for \xE5 stoppe","motor.back":"Rygg","motor.legs":"Ben","motor.head":"Hode","motor.feet":"F\xF8tter","motor.lumbar":"Korsrygg","motor.pillow":"Pute","motor.neck":"Nakke","motor.tilt":"Vipp","motor.hip":"Hofte","motor.bed_height":"Sengeh\xF8yde","motor.stair":"Trinn","motor.head_feet":"Hode og f\xF8tter","motor.both":"Rygg og ben","motor.all_motors":"Alle motorer","motor.waist":"Midje","motor.head_tilt":"Hodevipp","motor.headrest":"Hodest\xF8tte","motor.mid_body":"Midtparti","motor.t_flat":"T-flat","motor.main_motor":"Hovedmotor","motor.storage_lift":"Oppbevaringsl\xF8ft","motor.extra":"Ekstra motor","motor.upper_section":"\xD8vre del","motor.lower_section":"Nedre del","motor.lounge":"Lounge","motor.zero_gravity":"Nullgravitasjon","motor.lumbar_pillow":"Korsrygg og pute","motor.pillow_lumbar_tilt":"Pute- og korsryggvipp","motor.pillow_2":"Pute 2","motor.motor_1":"Motor 1","motor.motor_2":"Motor 2","motor.motor_3":"Motor 3","motor.motor_4":"Motor 4","motor.motor_5":"Motor 5","motor.motor_6":"Motor 6","motor.motor_7":"Motor 7","motor.motors_1_2":"Motor 1 og 2","motor.motors_2_3":"Motor 2 og 3","motor.motors_3_4":"Motor 3 og 4","motor.control_1":"Kontroll 1","motor.control_2":"Kontroll 2","motor.control_3":"Kontroll 3","motor.control_4":"Kontroll 4","motor.control_5":"Kontroll 5","status.connected":"Tilkoblet","status.connecting":"Kobler til","status.idle":"Hvilemodus, kobler til ved behov","status.disconnected":"Frakoblet","memory.set":"Lagre\u2026","memory.cancel":"Avbryt","memory.set_hint":"Trykk p\xE5 en posisjon for \xE5 lagre sengens n\xE5v\xE6rende posisjon der.","card.default_name":"Justerbar seng","card.no_device":"Velg en sengenhet i kortinnstillingene.","card.device_missing":"Denne sengen finnes ikke lenger i Home Assistant. Velg sengen p\xE5 nytt i kortinnstillingene.","card.no_entities":"Denne enheten har ingen sengekontroller enn\xE5. Koble til sengen og pr\xF8v igjen.","editor.device_id":"Sengenhet","editor.name":"Korttittel (valgfritt)","editor.sections":"Seksjoner","editor.memory_group":"Minnevalg","editor.show_graphic":"Vinkelgrafikk","editor.show_motors":"Posisjonskontroller","editor.show_firmness":"Fasthet","editor.show_presets":"Forh\xE5ndsvalg","editor.move_up":"Flytt opp","editor.move_down":"Flytt ned","editor.show_memory":"Minne","editor.memory_save":"Tillat lagring av posisjoner","editor.memory_slots":"Minneposisjoner som vises","editor.motors_group":"Motorer","editor.tap_to_move":"Trykk for \xE5 starte og stoppe bevegelse","editor.tap_to_move_hint":"Trykk p\xE5 en pil for \xE5 starte. Trykk p\xE5 en pil eller Stopp for \xE5 avslutte. Bevegelsen stopper av seg selv etter maks 30 sekunder.","editor.show_lighting":"Belysning","editor.show_massage":"Massasje","editor.show_climate":"Klima","editor.show_connection":"Tilkoblingskontroller","card.both_sides":"Begge sider","card.left_side":"Venstre","card.right_side":"H\xF8yre","combined.lights":"Begge sengelys","combined.on":"P\xE5","combined.off":"Av","combined.mixed":"\xC9n side p\xE5","sync.label":"Synkroniser begge til","sync.incomplete":"Noen posisjoner kunne ikke synkroniseres.","compact.open":"\xC5pne full sengevisning","compact.target":"Side","compact.target_missing":"Velg et tilgjengelig m\xE5l for handlinger i kortinnstillingene.","compact.no_position":"Posisjonsdata er utilgjengelige","editor.layout":"Utforming","editor.layout_full":"Fullt kort","editor.layout_compact":"Kompakt kort","editor.recipe_hint":"Velg et kompakt utgangspunkt, og tilpass valgene nedenfor.","editor.recipe_glance":"Kun oversikt","editor.recipe_quick":"Hurtighandlinger","editor.recipe_controls":"Kompakte kontroller","editor.compact_appearance":"Kompakt utseende","editor.compact_controls":"Kompakte kontroller","editor.compact_actions":"Hurtighandlinger og rekkef\xF8lge","editor.compact_actions_hint":"Velg forh\xE5ndsinnstillinger eller minneposisjoner. Bare handlinger for den valgte siden vises. Stopp legges til automatisk.","editor.compact_stop_hint":"Stopp vises sammen med bevegelseskontroller og stopper bevegelser startet fra dette kortet, ogs\xE5 etter sidebytte.","editor.actions_auto":"Automatiske favoritter","editor.compact_labels":"Sideinformasjon","editor.labels_angles":"Navn og posisjoner","editor.labels_names":"Bare navn","editor.labels_none":"Ingen","editor.show_header":"Tittel","editor.show_side_selector":"Sidevelger","editor.default_target":"Side som styres","editor.animate":"Animer posisjonsendringer","editor.navigation_path":"Sti til full visning (valgfritt)","editor.show_utility":"Verkt\xF8y","editor.compact_connection":"Tilkoblingsstatus","card.both":"Begge","section.saved_positions":"Lagrede posisjoner","editor.show_saved_positions":"Lagrede posisjoner","estimate.readout":"\u2248 {percent} %","estimate.readout_was":"Var \u2248 {percent} %","estimate.unknown":"Ukjent","estimate.not_calibrated":"Ikke kalibrert","estimate.chip_estimated":"Ansl\xE5tt","estimate.chip_unconfirmed":"Ubekreftet","estimate.chip_unknown":"Ukjent","estimate.alert_calibrate":"Ansl\xE5tte posisjoner er sl\xE5tt p\xE5, men ikke kalibrert enn\xE5.","estimate.calibrate_now":"Kalibrer n\xE5","estimate.alert_unconfirmed":"Posisjonen er ubekreftet etter omstart. Siste anslag: {values}. Lagrede posisjoner er satt p\xE5 pause til du bekrefter.","estimate.alert_unknown":"Posisjonen er ukjent: {reason}. Lagrede posisjoner er satt p\xE5 pause til du setter referansen.","estimate.reason_not_referenced":"ingen referanse er satt enn\xE5","estimate.reason_restart":"Home Assistant startet p\xE5 nytt","estimate.reason_failed_move":"en bevegelse mislyktes","estimate.reason_untracked_move":"sengen beveget seg uten tidtaking","estimate.reason_hardware_preset":"en forh\xE5ndsinnstilling eller et minne i sengen flyttet den","estimate.reason_remote":"du meldte at fjernkontrollen ble brukt","estimate.reason_connection_lost":"forbindelsen falt ut under en bevegelse","estimate.unchanged":"Den har ikke flyttet seg","estimate.set_reference":"Sett referanse\u2026","estimate.edit":"Rediger","estimate.done":"Ferdig","estimate.edit_hint":"Trykk p\xE5 en posisjon for \xE5 gi den nytt navn, flytte, oppdatere eller slette den.","estimate.save":"Lagre\u2026","estimate.footer":"Ansl\xE5tt fra bevegelsestid. Bruk av fjernkontrollen registreres ikke.","estimate.scope_both":"Begge sider","estimate.scope_left":"Bare venstre","estimate.scope_right":"Bare h\xF8yre","estimate.recalled":"Flyttet til {name} (ansl\xE5tt)","estimate.ref_title":"Sett referanse","estimate.ref_text":"Velg hvordan du f\xE5r en kjent posisjon. Sengen flytter seg aldri av seg selv for \xE5 finne den igjen.","estimate.ref_lowering":"Senkingen er ferdig. Sjekk at sengen ligger helt flatt, og bekreft.","estimate.ref_flat":"Sengen er flat n\xE5","estimate.ref_flat_detail":"{motors} er helt nede. Setter dem til 0 %.","estimate.ref_lower":"Senk til flat, s\xE5 bekrefter jeg","estimate.ref_lower_detail":"Senker i hele bevegelsestiden pluss en margin. Du bekrefter etterp\xE5 at den er flat.","estimate.ref_only":"Bare {motor}","estimate.ref_only_detail":"De andre motorene beholder anslaget sitt.","estimate.ref_lower_start":"Senk","estimate.ref_confirm":"Bekreft flat","estimate.save_title":"Lagre n\xE5v\xE6rende posisjon","estimate.name":"Navn","estimate.create_button":"Lag ogs\xE5 en knappeentitet","estimate.create_button_detail":"For automasjoner og tale.","estimate.save_note":"Henting flytter hver motor i den beregnede tiden. Regn med noen prosent avvik.","estimate.save_confirm":"Lagre","estimate.edit_title":"Rediger \xAB{name}\xBB","estimate.saved":"Lagret","estimate.now":"N\xE5","estimate.update_blocked":"\xABOppdater til n\xE5v\xE6rende\xBB krever at alle sidene den dekker er bekreftet. Sett en referanse f\xF8rst.","estimate.delete":"Slett","estimate.update":"Oppdater til n\xE5v\xE6rende","estimate.move_earlier":"Flytt fram","estimate.move_later":"Flytt bak","estimate.ref_lowering_running":"Sengen senkes lenger enn hele bevegelsestiden. Vent til den har stoppet, eller trykk Stopp.","editor.configure_dialog":"Konfigurer fullt kort i dialogen","editor.dialog_configuration":"Fullt kort i dialogen","editor.dialog_configuration_hint":"Disse innstillingene gjelder bare det fulle kortet i dialogen. Det kompakte kortet beholder sine egne innstillinger.","editor.back_to_compact":"Tilbake til kompakt konfigurasjon","compact.target_fixed":"Styrer: {side}","estimate.ref_flat_detail_one":"{motors} er helt nede. Setter den til 0 %.","action.motor_up":"{motor} opp","action.motor_down":"{motor} ned","action.motor_stop":"Stopp {motor}","card.memory_slot":"Minne {slot}","card.picker_name":"Adjustable Bed-kort","card.picker_description":"Styr en justerbar seng: posisjon, forh\xE5ndsvalg, minne, lys og massasje.","motor.tv_lift":"TV-heis","editor.graphic_group":"Sengegrafikk"};var Z={en:It,nb:Kt};function zi(s){let o=(s||"en").toLowerCase(),e=o.split("-")[0];return Z[o]?Z[o]:Z[e]?Z[e]:e==="nn"||e==="no"?Z.nb:Z.en}function f(s,o,e){return Oe(s?.locale?.language||s?.language,o,e)}function Oe(s,o,e){let i=zi(s)[o]??Z.en[o]??o;if(e)for(let[n,r]of Object.entries(e))i=i.replace(`{${n}}`,r);return i}var et="adjustable-bed-card";function Ni(){return typeof document<"u"?document.documentElement.lang||navigator.language:void 0}var Ut=s=>({type:et,name:Oe(s,"card.picker_name"),description:Oe(s,"card.picker_description"),preview:!0,documentationURL:"https://github.com/kristofferR/ha-adjustable-bed",getEntitySuggestion:(o,e)=>{let t=o.entities[e];return t?.platform!==z||!t.device_id?null:{config:{type:`custom:${et}`,device_id:t.device_id}}}});function Fi(s,o=Ni()){let e=s.customCards??=[],t=e.findIndex(i=>i.type===et);t===-1?e.push(Ut(o)):e[t]=Ut(o)}function je(s,o,e=window.customElements){e.get(s)||e.define(s,o)}typeof window<"u"&&Fi(window);var ze=globalThis,Ne=ze.ShadowRoot&&(ze.ShadyCSS===void 0||ze.ShadyCSS.nativeShadow)&&"adoptedStyleSheets"in Document.prototype&&"replace"in CSSStyleSheet.prototype,tt=Symbol(),Vt=new WeakMap,ge=class{constructor(o,e,t){if(this._$cssResult$=!0,t!==tt)throw Error("CSSResult is not constructable. Use `unsafeCSS` or `css` instead.");this.cssText=o,this.t=e}get styleSheet(){let o=this.o,e=this.t;if(Ne&&o===void 0){let t=e!==void 0&&e.length===1;t&&(o=Vt.get(e)),o===void 0&&((this.o=o=new CSSStyleSheet).replaceSync(this.cssText),t&&Vt.set(e,o))}return o}toString(){return this.cssText}},Wt=s=>new ge(typeof s=="string"?s:s+"",void 0,tt),fe=(s,...o)=>{let e=s.length===1?s[0]:o.reduce((t,i,n)=>t+(r=>{if(r._$cssResult$===!0)return r.cssText;if(typeof r=="number")return r;throw Error("Value passed to 'css' function must be a 'css' function result: "+r+". Use 'unsafeCSS' to pass non-literal values, but take care to ensure page security.")})(i)+s[n+1],s[0]);return new ge(e,s,tt)},qt=(s,o)=>{if(Ne)s.adoptedStyleSheets=o.map(e=>e instanceof CSSStyleSheet?e:e.styleSheet);else for(let e of o){let t=document.createElement("style"),i=ze.litNonce;i!==void 0&&t.setAttribute("nonce",i),t.textContent=e.cssText,s.appendChild(t)}},it=Ne?s=>s:s=>s instanceof CSSStyleSheet?(o=>{let e="";for(let t of o.cssRules)e+=t.cssText;return Wt(e)})(s):s;var{is:Gi,defineProperty:Ii,getOwnPropertyDescriptor:Ki,getOwnPropertyNames:Ui,getOwnPropertySymbols:Vi,getPrototypeOf:Wi}=Object,Fe=globalThis,Xt=Fe.trustedTypes,qi=Xt?Xt.emptyScript:"",Xi=Fe.reactiveElementPolyfillSupport,_e=(s,o)=>s,ve={toAttribute(s,o){switch(o){case Boolean:s=s?qi:null;break;case Object:case Array:s=s==null?s:JSON.stringify(s)}return s},fromAttribute(s,o){let e=s;switch(o){case Boolean:e=s!==null;break;case Number:e=s===null?null:Number(s);break;case Object:case Array:try{e=JSON.parse(s)}catch{e=null}}return e}},Ge=(s,o)=>!Gi(s,o),Yt={attribute:!0,type:String,converter:ve,reflect:!1,useDefault:!1,hasChanged:Ge};Symbol.metadata??=Symbol("metadata"),Fe.litPropertyMetadata??=new WeakMap;var F=class extends HTMLElement{static addInitializer(o){this._$Ei(),(this.l??=[]).push(o)}static get observedAttributes(){return this.finalize(),this._$Eh&&[...this._$Eh.keys()]}static createProperty(o,e=Yt){if(e.state&&(e.attribute=!1),this._$Ei(),this.prototype.hasOwnProperty(o)&&((e=Object.create(e)).wrapped=!0),this.elementProperties.set(o,e),!e.noAccessor){let t=Symbol(),i=this.getPropertyDescriptor(o,t,e);i!==void 0&&Ii(this.prototype,o,i)}}static getPropertyDescriptor(o,e,t){let{get:i,set:n}=Ki(this.prototype,o)??{get(){return this[e]},set(r){this[e]=r}};return{get:i,set(r){let a=i?.call(this);n?.call(this,r),this.requestUpdate(o,a,t)},configurable:!0,enumerable:!0}}static getPropertyOptions(o){return this.elementProperties.get(o)??Yt}static _$Ei(){if(this.hasOwnProperty(_e("elementProperties")))return;let o=Wi(this);o.finalize(),o.l!==void 0&&(this.l=[...o.l]),this.elementProperties=new Map(o.elementProperties)}static finalize(){if(this.hasOwnProperty(_e("finalized")))return;if(this.finalized=!0,this._$Ei(),this.hasOwnProperty(_e("properties"))){let e=this.properties,t=[...Ui(e),...Vi(e)];for(let i of t)this.createProperty(i,e[i])}let o=this[Symbol.metadata];if(o!==null){let e=litPropertyMetadata.get(o);if(e!==void 0)for(let[t,i]of e)this.elementProperties.set(t,i)}this._$Eh=new Map;for(let[e,t]of this.elementProperties){let i=this._$Eu(e,t);i!==void 0&&this._$Eh.set(i,e)}this.elementStyles=this.finalizeStyles(this.styles)}static finalizeStyles(o){let e=[];if(Array.isArray(o)){let t=new Set(o.flat(1/0).reverse());for(let i of t)e.unshift(it(i))}else o!==void 0&&e.push(it(o));return e}static _$Eu(o,e){let t=e.attribute;return t===!1?void 0:typeof t=="string"?t:typeof o=="string"?o.toLowerCase():void 0}constructor(){super(),this._$Ep=void 0,this.isUpdatePending=!1,this.hasUpdated=!1,this._$Em=null,this._$Ev()}_$Ev(){this._$ES=new Promise(o=>this.enableUpdating=o),this._$AL=new Map,this._$E_(),this.requestUpdate(),this.constructor.l?.forEach(o=>o(this))}addController(o){(this._$EO??=new Set).add(o),this.renderRoot!==void 0&&this.isConnected&&o.hostConnected?.()}removeController(o){this._$EO?.delete(o)}_$E_(){let o=new Map,e=this.constructor.elementProperties;for(let t of e.keys())this.hasOwnProperty(t)&&(o.set(t,this[t]),delete this[t]);o.size>0&&(this._$Ep=o)}createRenderRoot(){let o=this.shadowRoot??this.attachShadow(this.constructor.shadowRootOptions);return qt(o,this.constructor.elementStyles),o}connectedCallback(){this.renderRoot??=this.createRenderRoot(),this.enableUpdating(!0),this._$EO?.forEach(o=>o.hostConnected?.())}enableUpdating(o){}disconnectedCallback(){this._$EO?.forEach(o=>o.hostDisconnected?.())}attributeChangedCallback(o,e,t){this._$AK(o,t)}_$ET(o,e){let t=this.constructor.elementProperties.get(o),i=this.constructor._$Eu(o,t);if(i!==void 0&&t.reflect===!0){let n=(t.converter?.toAttribute!==void 0?t.converter:ve).toAttribute(e,t.type);this._$Em=o,n==null?this.removeAttribute(i):this.setAttribute(i,n),this._$Em=null}}_$AK(o,e){let t=this.constructor,i=t._$Eh.get(o);if(i!==void 0&&this._$Em!==i){let n=t.getPropertyOptions(i),r=typeof n.converter=="function"?{fromAttribute:n.converter}:n.converter?.fromAttribute!==void 0?n.converter:ve;this._$Em=i;let a=r.fromAttribute(e,n.type);this[i]=a??this._$Ej?.get(i)??a,this._$Em=null}}requestUpdate(o,e,t,i=!1,n){if(o!==void 0){let r=this.constructor;if(i===!1&&(n=this[o]),t??=r.getPropertyOptions(o),!((t.hasChanged??Ge)(n,e)||t.useDefault&&t.reflect&&n===this._$Ej?.get(o)&&!this.hasAttribute(r._$Eu(o,t))))return;this.C(o,e,t)}this.isUpdatePending===!1&&(this._$ES=this._$EP())}C(o,e,{useDefault:t,reflect:i,wrapped:n},r){t&&!(this._$Ej??=new Map).has(o)&&(this._$Ej.set(o,r??e??this[o]),n!==!0||r!==void 0)||(this._$AL.has(o)||(this.hasUpdated||t||(e=void 0),this._$AL.set(o,e)),i===!0&&this._$Em!==o&&(this._$Eq??=new Set).add(o))}async _$EP(){this.isUpdatePending=!0;try{await this._$ES}catch(e){Promise.reject(e)}let o=this.scheduleUpdate();return o!=null&&await o,!this.isUpdatePending}scheduleUpdate(){return this.performUpdate()}performUpdate(){if(!this.isUpdatePending)return;if(!this.hasUpdated){if(this.renderRoot??=this.createRenderRoot(),this._$Ep){for(let[i,n]of this._$Ep)this[i]=n;this._$Ep=void 0}let t=this.constructor.elementProperties;if(t.size>0)for(let[i,n]of t){let{wrapped:r}=n,a=this[i];r!==!0||this._$AL.has(i)||a===void 0||this.C(i,void 0,n,a)}}let o=!1,e=this._$AL;try{o=this.shouldUpdate(e),o?(this.willUpdate(e),this._$EO?.forEach(t=>t.hostUpdate?.()),this.update(e)):this._$EM()}catch(t){throw o=!1,this._$EM(),t}o&&this._$AE(e)}willUpdate(o){}_$AE(o){this._$EO?.forEach(e=>e.hostUpdated?.()),this.hasUpdated||(this.hasUpdated=!0,this.firstUpdated(o)),this.updated(o)}_$EM(){this._$AL=new Map,this.isUpdatePending=!1}get updateComplete(){return this.getUpdateComplete()}getUpdateComplete(){return this._$ES}shouldUpdate(o){return!0}update(o){this._$Eq&&=this._$Eq.forEach(e=>this._$ET(e,this[e])),this._$EM()}updated(o){}firstUpdated(o){}};F.elementStyles=[],F.shadowRootOptions={mode:"open"},F[_e("elementProperties")]=new Map,F[_e("finalized")]=new Map,Xi?.({ReactiveElement:F}),(Fe.reactiveElementVersions??=[]).push("2.1.2");var ct=globalThis,Zt=s=>s,Ie=ct.trustedTypes,Jt=Ie?Ie.createPolicy("lit-html",{createHTML:s=>s}):void 0,si="$lit$",q=`lit$${Math.random().toFixed(9).slice(2)}$`,ni="?"+q,Yi=`<${ni}>`,ee=document,ye=()=>ee.createComment(""),we=s=>s===null||typeof s!="object"&&typeof s!="function",dt=Array.isArray,Zi=s=>dt(s)||typeof s?.[Symbol.iterator]=="function",ot=`[ \t
\f\r]`,be=/<(?:(!--|\/[^a-zA-Z])|(\/?[a-zA-Z][^>\s]*)|(\/?$))/g,Qt=/-->/g,ei=/>/g,J=RegExp(`>|${ot}(?:([^\\s"'>=/]+)(${ot}*=${ot}*(?:[^ \t
\f\r"'\`<>=]|("|')|))|$)`,"g"),ti=/'/g,ii=/"/g,ri=/^(?:script|style|textarea|title)$/i,ht=s=>(o,...e)=>({_$litType$:s,strings:o,values:e}),h=ht(1),G=ht(2),So=ht(3),te=Symbol.for("lit-noChange"),d=Symbol.for("lit-nothing"),oi=new WeakMap,Q=ee.createTreeWalker(ee,129);function ai(s,o){if(!dt(s)||!s.hasOwnProperty("raw"))throw Error("invalid template strings array");return Jt!==void 0?Jt.createHTML(o):o}var Ji=(s,o)=>{let e=s.length-1,t=[],i,n=o===2?"<svg>":o===3?"<math>":"",r=be;for(let a=0;a<e;a++){let l=s[a],c,u,p=-1,g=0;for(;g<l.length&&(r.lastIndex=g,u=r.exec(l),u!==null);)g=r.lastIndex,r===be?u[1]==="!--"?r=Qt:u[1]!==void 0?r=ei:u[2]!==void 0?(ri.test(u[2])&&(i=RegExp("</"+u[2],"g")),r=J):u[3]!==void 0&&(r=J):r===J?u[0]===">"?(r=i??be,p=-1):u[1]===void 0?p=-2:(p=r.lastIndex-u[2].length,c=u[1],r=u[3]===void 0?J:u[3]==='"'?ii:ti):r===ii||r===ti?r=J:r===Qt||r===ei?r=be:(r=J,i=void 0);let b=r===J&&s[a+1].startsWith("/>")?" ":"";n+=r===be?l+Yi:p>=0?(t.push(c),l.slice(0,p)+si+l.slice(p)+q+b):l+q+(p===-2?a:b)}return[ai(s,n+(s[e]||"<?>")+(o===2?"</svg>":o===3?"</math>":"")),t]},$e=class s{constructor({strings:o,_$litType$:e},t){let i;this.parts=[];let n=0,r=0,a=o.length-1,l=this.parts,[c,u]=Ji(o,e);if(this.el=s.createElement(c,t),Q.currentNode=this.el.content,e===2||e===3){let p=this.el.content.firstChild;p.replaceWith(...p.childNodes)}for(;(i=Q.nextNode())!==null&&l.length<a;){if(i.nodeType===1){if(i.hasAttributes())for(let p of i.getAttributeNames())if(p.endsWith(si)){let g=u[r++],b=i.getAttribute(p).split(q),v=/([.?@])?(.*)/.exec(g);l.push({type:1,index:n,name:v[2],strings:b,ctor:v[1]==="."?nt:v[1]==="?"?rt:v[1]==="@"?at:re}),i.removeAttribute(p)}else p.startsWith(q)&&(l.push({type:6,index:n}),i.removeAttribute(p));if(ri.test(i.tagName)){let p=i.textContent.split(q),g=p.length-1;if(g>0){i.textContent=Ie?Ie.emptyScript:"";for(let b=0;b<g;b++)i.append(p[b],ye()),Q.nextNode(),l.push({type:2,index:++n});i.append(p[g],ye())}}}else if(i.nodeType===8)if(i.data===ni)l.push({type:2,index:n});else{let p=-1;for(;(p=i.data.indexOf(q,p+1))!==-1;)l.push({type:7,index:n}),p+=q.length-1}n++}}static createElement(o,e){let t=ee.createElement("template");return t.innerHTML=o,t}};function ne(s,o,e=s,t){if(o===te)return o;let i=t!==void 0?e._$Co?.[t]:e._$Cl,n=we(o)?void 0:o._$litDirective$;return i?.constructor!==n&&(i?._$AO?.(!1),n===void 0?i=void 0:(i=new n(s),i._$AT(s,e,t)),t!==void 0?(e._$Co??=[])[t]=i:e._$Cl=i),i!==void 0&&(o=ne(s,i._$AS(s,o.values),i,t)),o}var st=class{constructor(o,e){this._$AV=[],this._$AN=void 0,this._$AD=o,this._$AM=e}get parentNode(){return this._$AM.parentNode}get _$AU(){return this._$AM._$AU}u(o){let{el:{content:e},parts:t}=this._$AD,i=(o?.creationScope??ee).importNode(e,!0);Q.currentNode=i;let n=Q.nextNode(),r=0,a=0,l=t[0];for(;l!==void 0;){if(r===l.index){let c;l.type===2?c=new xe(n,n.nextSibling,this,o):l.type===1?c=new l.ctor(n,l.name,l.strings,this,o):l.type===6&&(c=new lt(n,this,o)),this._$AV.push(c),l=t[++a]}r!==l?.index&&(n=Q.nextNode(),r++)}return Q.currentNode=ee,i}p(o){let e=0;for(let t of this._$AV)t!==void 0&&(t.strings!==void 0?(t._$AI(o,t,e),e+=t.strings.length-2):t._$AI(o[e])),e++}},xe=class s{get _$AU(){return this._$AM?._$AU??this._$Cv}constructor(o,e,t,i){this.type=2,this._$AH=d,this._$AN=void 0,this._$AA=o,this._$AB=e,this._$AM=t,this.options=i,this._$Cv=i?.isConnected??!0}get parentNode(){let o=this._$AA.parentNode,e=this._$AM;return e!==void 0&&o?.nodeType===11&&(o=e.parentNode),o}get startNode(){return this._$AA}get endNode(){return this._$AB}_$AI(o,e=this){o=ne(this,o,e),we(o)?o===d||o==null||o===""?(this._$AH!==d&&this._$AR(),this._$AH=d):o!==this._$AH&&o!==te&&this._(o):o._$litType$!==void 0?this.$(o):o.nodeType!==void 0?this.T(o):Zi(o)?this.k(o):this._(o)}O(o){return this._$AA.parentNode.insertBefore(o,this._$AB)}T(o){this._$AH!==o&&(this._$AR(),this._$AH=this.O(o))}_(o){this._$AH!==d&&we(this._$AH)?this._$AA.nextSibling.data=o:this.T(ee.createTextNode(o)),this._$AH=o}$(o){let{values:e,_$litType$:t}=o,i=typeof t=="number"?this._$AC(o):(t.el===void 0&&(t.el=$e.createElement(ai(t.h,t.h[0]),this.options)),t);if(this._$AH?._$AD===i)this._$AH.p(e);else{let n=new st(i,this),r=n.u(this.options);n.p(e),this.T(r),this._$AH=n}}_$AC(o){let e=oi.get(o.strings);return e===void 0&&oi.set(o.strings,e=new $e(o)),e}k(o){dt(this._$AH)||(this._$AH=[],this._$AR());let e=this._$AH,t,i=0;for(let n of o)i===e.length?e.push(t=new s(this.O(ye()),this.O(ye()),this,this.options)):t=e[i],t._$AI(n),i++;i<e.length&&(this._$AR(t&&t._$AB.nextSibling,i),e.length=i)}_$AR(o=this._$AA.nextSibling,e){for(this._$AP?.(!1,!0,e);o!==this._$AB;){let t=Zt(o).nextSibling;Zt(o).remove(),o=t}}setConnected(o){this._$AM===void 0&&(this._$Cv=o,this._$AP?.(o))}},re=class{get tagName(){return this.element.tagName}get _$AU(){return this._$AM._$AU}constructor(o,e,t,i,n){this.type=1,this._$AH=d,this._$AN=void 0,this.element=o,this.name=e,this._$AM=i,this.options=n,t.length>2||t[0]!==""||t[1]!==""?(this._$AH=Array(t.length-1).fill(new String),this.strings=t):this._$AH=d}_$AI(o,e=this,t,i){let n=this.strings,r=!1;if(n===void 0)o=ne(this,o,e,0),r=!we(o)||o!==this._$AH&&o!==te,r&&(this._$AH=o);else{let a=o,l,c;for(o=n[0],l=0;l<n.length-1;l++)c=ne(this,a[t+l],e,l),c===te&&(c=this._$AH[l]),r||=!we(c)||c!==this._$AH[l],c===d?o=d:o!==d&&(o+=(c??"")+n[l+1]),this._$AH[l]=c}r&&!i&&this.j(o)}j(o){o===d?this.element.removeAttribute(this.name):this.element.setAttribute(this.name,o??"")}},nt=class extends re{constructor(){super(...arguments),this.type=3}j(o){this.element[this.name]=o===d?void 0:o}},rt=class extends re{constructor(){super(...arguments),this.type=4}j(o){this.element.toggleAttribute(this.name,!!o&&o!==d)}},at=class extends re{constructor(o,e,t,i,n){super(o,e,t,i,n),this.type=5}_$AI(o,e=this){if((o=ne(this,o,e,0)??d)===te)return;let t=this._$AH,i=o===d&&t!==d||o.capture!==t.capture||o.once!==t.once||o.passive!==t.passive,n=o!==d&&(t===d||i);i&&this.element.removeEventListener(this.name,this,t),n&&this.element.addEventListener(this.name,this,o),this._$AH=o}handleEvent(o){typeof this._$AH=="function"?this._$AH.call(this.options?.host??this.element,o):this._$AH.handleEvent(o)}},lt=class{constructor(o,e,t){this.element=o,this.type=6,this._$AN=void 0,this._$AM=e,this.options=t}get _$AU(){return this._$AM._$AU}_$AI(o){ne(this,o)}};var Qi=ct.litHtmlPolyfillSupport;Qi?.($e,xe),(ct.litHtmlVersions??=[]).push("3.3.3");var li=(s,o,e)=>{let t=e?.renderBefore??o,i=t._$litPart$;if(i===void 0){let n=e?.renderBefore??null;t._$litPart$=i=new xe(o.insertBefore(ye(),n),n,void 0,e??{})}return i._$AI(s),i};var pt=globalThis,D=class extends F{constructor(){super(...arguments),this.renderOptions={host:this},this._$Do=void 0}createRenderRoot(){let o=super.createRenderRoot();return this.renderOptions.renderBefore??=o.firstChild,o}update(o){let e=this.render();this.hasUpdated||(this.renderOptions.isConnected=this.isConnected),super.update(o),this._$Do=li(e,this.renderRoot,this.renderOptions)}connectedCallback(){super.connectedCallback(),this._$Do?.setConnected(!0)}disconnectedCallback(){super.disconnectedCallback(),this._$Do?.setConnected(!1)}render(){return te}};D._$litElement$=!0,D.finalized=!0,pt.litElementHydrateSupport?.({LitElement:D});var eo=pt.litElementPolyfillSupport;eo?.({LitElement:D});(pt.litElementVersions??=[]).push("4.2.2");var ke=s=>Math.max(0,Math.min(75,s)),ae=s=>`is-${s.angle===void 0?"unknown":s.feedback??"measured"}`,ci=s=>s.angle===void 0?"?":s.readout??`${Math.round(s.angle)}\xB0`;function di(s){let o=s.middle?122:150,e=s.middle?178:150,t=ke(s.middle?.angle??0)/75*28;return{upperTransform:`rotate(${ke(s.upper.angle??0)} ${o} 70)`,lowerTransform:`rotate(${-ke(s.lower.angle??0)} ${e} 70)`,upperWidth:o-42,lowerX:e,lowerWidth:258-e,middlePath:`M 125 58 C 137 ${58-t} 163 ${58-t} 175 58 L 175 76 C 163 ${76-t} 137 ${76-t} 125 76 Z`}}function ut(s,o="theme"){let e=di(s),t=e.upperTransform,i=e.lowerTransform,n=(r,a)=>s.stackLabels&&a.label?G`<text x=${r} y="124" text-anchor="middle" class="bed-graphic-label"><tspan
        x=${r}>${a.label}</tspan><tspan x=${r} dy="14">${ci(a)}</tspan></text>`:G`<text x=${r} y="128" text-anchor="middle" class="bed-graphic-label">${`${a.label?`${a.label} `:""}${ci(a)}`}</text>`;return G`
    <svg
      class="bed-graphic bed-graphic-${o} ${s.moving?"is-moving":""}"
      viewBox=${s.stackLabels?"0 -44 300 190":"0 -44 300 180"}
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
        <g class="bed-panel ${ae(s.lower)}" transform=${i}>
          <rect class="bed-surface" x=${e.lowerX} y="58" width=${e.lowerWidth} height="18" rx="6" />
        </g>

        <!-- head/back panel (left of hinge) with pillow -->
        <g class="bed-panel ${ae(s.upper)}" transform=${t}>
          <rect class="bed-surface" x="42" y="58" width=${e.upperWidth} height="18" rx="6" />
          <rect class="bed-surface bed-pillow" x="50" y="49" width="40" height="11" rx="5" />
        </g>
        ${s.middle?G`<g class="bed-panel bed-lumbar-panel ${ae(s.middle)}">
          <path class="bed-surface" d=${e.middlePath} />
        </g>`:""}
      </g>

      ${s.showLabels!==!1?G`
      ${n(s.middle?80:86,s.upper)}
      ${s.middle?n(150,s.middle):""}
      ${n(s.middle?220:214,s.lower)}
      `:""}
    </svg>
  `}function mt(s){let o=(e,t)=>{let i=di(t);return G`
    <g
      class="dual-bed-side dual-bed-side-${e} ${t.moving?"is-moving":""}"
      fill=${`url(#abDual${e==="left"?"Left":"Right"})`}
    >
      <g
        class="dual-bed-panel ${ae(t.lower)}"
        transform=${i.lowerTransform}
      >
        <rect class="dual-bed-surface" x=${i.lowerX} y="58" width=${i.lowerWidth} height="18" rx="6" />
      </g>
      <g
        class="dual-bed-panel ${ae(t.upper)}"
        transform=${i.upperTransform}
      >
        <rect class="dual-bed-surface" x="42" y="58" width=${i.upperWidth} height="18" rx="6" />
        <rect class="dual-bed-surface dual-bed-pillow" x="50" y="49" width="40" height="11" rx="5" />
      </g>
      ${t.middle?G`<g class="dual-bed-panel bed-lumbar-panel ${ae(t.middle)}">
        <path class="dual-bed-surface" d=${i.middlePath} />
      </g>`:""}
    </g>
  `};return G`
    <svg
      class="bed-graphic dual-bed-graphic ${s.left.moving||s.right.moving?"is-moving":""}"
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
      ${o("right",s.right)}
      ${o("left",s.left)}
    </svg>
  `}var hi=s=>typeof s=="number"&&Number.isFinite(s)?s:void 0;function Ee(s,o){let e=o.estimate,t=e?s?.states[e]:void 0;if(!e||!t)return;let i=t.attributes,n=typeof i.bed_side=="string"?i.bed_side:void 0;if(t.state==="unavailable")return{motor:o.key,entityId:e,state:"not_calibrated",side:n};let r=i.estimate_state,a=r==="tracking"||r==="unconfirmed"||r==="unknown"?r:"unknown",l=Number.parseFloat(t.state);return{motor:o.key,entityId:e,state:a,percent:a==="tracking"&&Number.isFinite(l)?l:hi(i.last_estimate),reason:typeof i.estimate_reason=="string"?i.estimate_reason:void 0,maxAngle:hi(i.max_angle),side:n}}function le(s,o){return o.flatMap(e=>{let t=Ee(s,e);return t?[t]:[]})}function X(s,o){let e=s.percent===void 0?void 0:`${Math.round(s.percent)}`;return s.state==="tracking"&&e!==void 0?o("estimate.readout",{percent:e}):s.state==="unconfirmed"&&e!==void 0?o("estimate.readout_was",{percent:e}):s.state==="not_calibrated"?o("estimate.not_calibrated"):o("estimate.unknown")}function gt(s){if(s.length!==0)return s.some(o=>o.state==="unknown"||o.state==="not_calibrated")?"unknown":s.some(o=>o.state==="unconfirmed")?"unconfirmed":"estimated"}function pi(s){if(s.some(t=>t.state==="not_calibrated"))return{kind:"calibrate"};let o=s.filter(t=>t.state==="unknown");if(o.length)return{kind:"unknown",reason:o[0].reason};let e=s.filter(t=>t.state==="unconfirmed");if(e.length)return{kind:"unconfirmed",estimates:e}}function ft(s,o){let e=o?s?.states[o]?.attributes.positions:void 0;return Array.isArray(e)?e.flatMap(t=>{if(!t||typeof t!="object")return[];let{id:i,name:n,button:r,beds:a}=t;return typeof i!="string"||typeof n!="string"||!a||typeof a!="object"?[]:[{id:i,name:n,button:r!==!1,beds:a}]}):[]}function _t(s,o){return s.filter(e=>{let t=Object.keys(e.beds);return t.length>0&&t.every(i=>o.includes(i))})}function ui(s){let o=Object.keys(s.beds);return o.includes("left")&&o.includes("right")?"both":o.includes("left")?"left":o.includes("right")?"right":"bed"}function mi(s,o){let e=Object.entries(s.beds);return e.length>0&&e.every(([t,i])=>{let n=o[t]??[],r=Object.keys(i);return r.length>0&&r.every(a=>n.find(l=>l.motor===a)?.state==="tracking")})}function gi(s,o){return Array.isArray(s)&&s.length>0&&o.length===2&&o.every(e=>s.every(t=>e.find(i=>i.motor===t)?.state==="tracking"))}function Ke(s){return s.length>0&&s.every(o=>o.state==="tracking")}function fi(s){if(!(!s||s.state!=="tracking")&&!(s.percent===void 0||s.maxAngle===void 0))return s.percent/100*s.maxAngle}function Se(s){let o=s.find(i=>i.key==="back"||i.key==="head"),e=s.find(i=>i.key==="legs"||i.key==="feet"),t=s.find(i=>i.key==="lumbar");return o&&e?{upper:o,lower:e,...t?{middle:t}:{}}:void 0}function _i(s,o,e=!1){let t=s.motors.filter(n=>{let r=n.angle??n.position,a=o.states[r??""]?.attributes.unit_of_measurement;return a==="\xB0"||e&&a==="%"}),i=s.motors.filter(n=>{let r=o.states[n.estimate??""];return r!==void 0&&(e||typeof r.attributes.max_angle=="number")});return Se(t)!==void 0||Se(i)!==void 0}function Ue(s,o=!1){if(!o)return s;let e=Se(s);if(!e?.middle)return s;let t=[e.upper,e.middle,e.lower];return[...t,...s.filter(i=>!t.includes(i))]}function vi(s){let o=Math.max(0,Math.min(100,s));return{angle:o*.75,readout:`${Math.round(o)}%`}}function bi(s,o,e=!1){let t=s.angle??s.position,i=o.states[t??""],n=i?.attributes.unit_of_measurement;if(n!=="\xB0"&&n!=="%"||n==="%"&&!e)return;let r=i.state.trim();if(r==="")return;let a=Number(r);if(Number.isFinite(a))return n==="\xB0"?{angle:a}:vi(a)}function vt(s,o,e){if(!s)return;if(!o){let n=fi(s);return n===void 0?void 0:{angle:n,readout:`\u2248 ${Math.round(ke(n))}\xB0`,feedback:"estimated"}}let{percent:t,state:i}=s;return t===void 0||i!=="tracking"&&i!=="unconfirmed"?{feedback:"unknown"}:{...vi(t),readout:X(s,e),feedback:i==="tracking"?"estimated":"unconfirmed"}}var Ve=s=>!!(s.cover||s.up||s.down),bt=s=>s.motors.filter(o=>o.position&&!Ve(o)),yt=s=>s.motors.some(Ve)||bt(s).length>0||!!s.synchro||!!s.controlSide||!!s.stop||!!s.extraStops?.length||!!s.motorExtras?.length,wt=s=>me(s.lights)||!!s.lights.state,$t=s=>s.presets.length+s.presetSaves.length>0,xt=({massage:s})=>s.buttons.length>0||s.numbers.length>0||!!s.selects?.length||!!s.switches?.length||!!s.states?.length||!!s.timer,kt=s=>s.utility.length>0||!!s.utilitySwitches?.length||!!s.utilityNumbers?.length||!!s.utilitySelects?.length||!!s.utilityStates?.length,Et=({climate:s})=>[...s.entities,...s.selects,...s.numbers];function Te(s,o,e){return{graphic:_i(s,o,e?.show_percentage_graphic===!0),motors:yt(s),firmness:s.firmness.length>0,presets:$t(s),saved_positions:!!s.savedPositions,memory:s.memory.length>0,lighting:wt(s),massage:xt(s),utility:kt(s),climate:Et(s).length>0,connection:!!(s.connect||s.disconnect)}}var to={attribute:!0,type:String,converter:ve,reflect:!1,hasChanged:Ge},io=(s=to,o,e)=>{let{kind:t,metadata:i}=e,n=globalThis.litPropertyMetadata.get(i);if(n===void 0&&globalThis.litPropertyMetadata.set(i,n=new Map),t==="setter"&&((s=Object.create(s)).wrapped=!0),n.set(e.name,s),t==="accessor"){let{name:r}=e;return{set(a){let l=o.get.call(this);o.set.call(this,a),this.requestUpdate(r,l,s,!0,a)},init(a){return a!==void 0&&this.C(r,void 0,s,a),a}}}if(t==="setter"){let{name:r}=e;return function(a){let l=this[r];o.call(this,a),this.requestUpdate(r,l,s,!0,a)}}throw Error("Unsupported decorator location: "+t)};function ce(s){return(o,e)=>typeof e=="object"?io(s,o,e):((t,i,n)=>{let r=i.hasOwnProperty(n);return i.constructor.createProperty(n,t),r?Object.getOwnPropertyDescriptor(i,n):void 0})(s,o,e)}function P(s){return ce({...s,state:!0,attribute:!1})}var wi=["glance","quick","controls"],$i=Object.fromEntries(N.map(s=>[`show_${s}`,!0])),xi={name:"",show_header:!0,animate:!0,show_graphic_labels:!0,show_percentage_graphic:!1,show_lumbar_graphic:!1,...$i,section_order:[],memory_save:!0,memory_slots:[],tap_to_move:!1};function qe(s){return{...s,show_header:!0,...$i,...s.dialog_config,type:s.type,device_id:s.device_id,layout:"full",open_dialog:!1,navigation_path:void 0,dialog_config:void 0}}function ki(s,o){let e={...s,layout:"compact",show_header:!0,show_graphic:!0,compact_labels:o==="glance"?"names":"angles",show_side_selector:!0,show_motors:o==="controls",show_lighting:!1,show_connection:!1,animate:!0};return o==="glance"?e.compact_actions=[]:delete e.compact_actions,e}function Ei(s,o){return[...o.presets,...o.memory.flatMap(e=>e.goto?[e.goto]:[])].flatMap(e=>{let t=s.entities[e]?.translation_key;return t?[{key:t,entityId:e}]:[]})}function yi(s,o){let e=s.entities[o],t=s.states[o]?.attributes.bed_side;return Object.values(s.entities).some(i=>i.entity_id!==o&&i.device_id===e?.device_id&&i.translation_key===e?.translation_key&&s.states[i.entity_id]?.attributes.bed_side===t)}function Si(s,o,e){if(!e.includes(".")){let l=[...o].reverse();return l.find(c=>c.key===e)??l.find(c=>c.key.replace(/_(left|right|both)$/,"")===e)}let t=o.find(l=>l.entityId===e);if(t)return t;let i=s.entities[e]?.translation_key,n=o.filter(l=>l.key===i),r=S(s,e),a=n.find(l=>S(s,l.entityId)===r);return a||(n.length===1&&!yi(s,e)&&!yi(s,n[0].entityId)?n[0]:void 0)}function de(s,o,e){let t=Ei(s,o);if(e){let r=e.flatMap(a=>{let l=Si(s,t,a);return l?[l]:[]});return r.filter((a,l)=>r.findIndex(c=>c.entityId===a.entityId)===l)}let i=t.find(r=>r.key==="preset_flat"),n=t.find(r=>r.key.startsWith("preset_memory_"))??t.find(r=>r!==i);return[i,n].filter(r=>r!==void 0)}function St(s,o,e,t){let i=[],n=l=>i.find(({action:c,sideOptions:u})=>Si(s,u,l)?.entityId===c.entityId),r=e?[e,...o.filter(l=>l!==e)]:o;for(let l of r){let c=Ei(s,l.bed);for(let u of c)n(u.entityId)||i.push({action:u,sideOptions:c})}let a=(t??(e?de(s,e.bed).map(l=>l.entityId):[])).flatMap(l=>{let c=n(l);return c?[c.action.entityId]:[]});return{options:i.map(({action:l})=>l),selected:[...new Set(a)]}}function Ce(s){return s.stop?[s.stop]:s.motors.flatMap(o=>o.cover?[o.cover]:[])}function Xe(s){if(!(!s||!s.startsWith("/")||/^\/[/\\]/.test(s)||/[\\\s]/.test(s)))return s}function I(s,o){let e=De(s,o),t=ue(s,e);if(e&&t.length){let i=t.map(r=>({key:r,label:j(s,r)??r,bed:H(s,r)})),n=H(s,e);return se(n,i.map(r=>r.bed)),[{key:"both",label:f(s,"card.both_sides"),bed:n},...i]}if(Le(s,o)){let i=["both","left","right"].map(n=>({key:n,label:f(s,`card.${n==="both"?"both_sides":`${n}_side`}`),bed:H(s,o,n)}));return se(i[0].bed,[i[1].bed,i[2].bed]),i}return[{key:"both",label:f(s,"card.both_sides"),bed:H(s,o)}]}var Ti="5.1.0";var oo="M7.41 15.41 12 10.83l4.59 4.58L18 14l-6-6-6 6z",so="M7.41 8.59 12 13.17l4.59-4.58L18 10l-6 6-6-6z",no=(s,o)=>s.length===o.length&&s.every((e,t)=>e===o[t]),ie=class extends D{constructor(){super(...arguments);this._editingDialog=!1;this._computeLabel=e=>f(this.hass,`editor.${e.name}`)}get _config(){return this._editingDialog&&this._rootConfig?qe(this._rootConfig):this._rootConfig}setConfig(e){this._rootConfig=e,(e.layout!=="compact"||!e.open_dialog)&&(this._editingDialog=!1)}_bed(){let e=this._config?.device_id;if(!this.hass||!e)return;let t=I(this.hass,e).map(r=>r.bed),i=t[0];if(!i)return;let n=new Map;for(let r of t)for(let a of r.memory){let l=n.get(a.slot);n.set(a.slot,{slot:a.slot,goto:l?.goto??a.goto,save:l?.save??a.save})}return{...i,memory:[...n.values()].sort((r,a)=>r.slot-a.slot)}}_presentKeys(e){let t=this.hass?I(this.hass,this._config?.device_id).map(i=>i.bed):[e];return N.filter(i=>t.some(n=>Te(n,this.hass,this._config)[i]))}_orderedKeys(e){let t=this._presentKeys(e),n=(this._config?.section_order??[]).filter(a=>t.includes(a)),r=t.filter(a=>!n.includes(a));return[...n,...r]}_memorySlots(e){return e?e.memory.map(t=>t.slot):[]}_slotLabel(e){let t=e.goto??e.save,i=f(this.hass,"card.memory_slot",{slot:String(e.slot)});return t?S(this.hass,t,i):i}_savedActionIds(e){let t=e.compact_actions;if(!this.hass||!Array.isArray(t)||t.every(l=>typeof l!="string"||l.includes(".")))return t;let i=I(this.hass,e.device_id),n=i.find(l=>l.key===(e.default_target??"both"));if(!t.every(l=>typeof l=="string"))return t;let r=St(this.hass,i,n,t).selected;if(r.length!==new Set(t).size)return t;let a=l=>de(this.hass,l.bed,t).map(c=>c.entityId).join()===de(this.hass,l.bed,r).map(c=>c.entityId).join();return i.every(a)?r:t}_emit(e){if(e.type=e.type??"custom:adjustable-bed-card",e.name||delete e.name,this._editingDialog||(e.compact_actions=this._savedActionIds(e)),e.compact_actions===void 0&&delete e.compact_actions,this._editingDialog&&this._rootConfig){let t=Object.fromEntries(Object.entries(xi).map(([i,n])=>[i,e[i]??n]));e={...this._rootConfig,dialog_config:{...this._rootConfig.dialog_config,...t}}}this.dispatchEvent(new CustomEvent("config-changed",{detail:{config:e},bubbles:!0,composed:!0}))}get _cfg(){return{...this._config??{}}}_deviceSchema(){return this._editingDialog?[{name:"name",selector:{text:{}}}]:[{name:"device_id",required:!0,selector:{device:{integration:"adjustable_bed"}}},{name:"name",selector:{text:{}}}]}_deviceChanged(e){e.stopPropagation();let t=e.detail.value,i=this._cfg;this._editingDialog||(i.device_id!==t.device_id&&delete i.default_target,i.device_id=t.device_id||void 0),t.name?i.name=t.name:delete i.name,this._emit(i)}_toggleSection(e,t){let i=this._cfg;t?delete i[`show_${e}`]:i[`show_${e}`]=!1,this._emit(i)}_moveSection(e,t,i){let n=this._orderedKeys(e),r=n.indexOf(t),a=r+i;if(r<0||a<0||a>=n.length)return;[n[r],n[a]]=[n[a],n[r]];let l=this._cfg;no(n,this._presentKeys(e))?delete l.section_order:l.section_order=n,this._emit(l)}_setMemorySave(e){let t=this._cfg;e?delete t.memory_save:t.memory_save=!1,this._emit(t)}_slotChecked(e){let t=this._config?.memory_slots;return!t||!t.length||t.map(Number).includes(e)}_toggleSlot(e,t,i){let n=this._memorySlots(e),r=this._config?.memory_slots,a=r&&r.length?r.map(Number):[...n];i?a.includes(t)||a.push(t):a=a.filter(c=>c!==t),a.sort((c,u)=>c-u);let l=this._cfg;a.length===n.length?delete l.memory_slots:l.memory_slots=a,this._emit(l)}_sectionsGroup(e){let t=this._orderedKeys(e);return t.length?h`
      <div class="group">
        <div class="group-title">${f(this.hass,"editor.sections")}</div>
        ${t.map((i,n)=>{let r=this._config?.[`show_${i}`]!==!1;return h`
            <div class="row">
              <div class="reorder">
                <button
                  class="icon-btn"
                  ?disabled=${n===0}
                  @click=${()=>this._moveSection(e,i,-1)}
                  title=${f(this.hass,"editor.move_up")}
                  aria-label=${f(this.hass,"editor.move_up")}
                >
                  <svg viewBox="0 0 24 24"><path d=${oo}></path></svg>
                </button>
                <button
                  class="icon-btn"
                  ?disabled=${n===t.length-1}
                  @click=${()=>this._moveSection(e,i,1)}
                  title=${f(this.hass,"editor.move_down")}
                  aria-label=${f(this.hass,"editor.move_down")}
                >
                  <svg viewBox="0 0 24 24"><path d=${so}></path></svg>
                </button>
              </div>
              <ha-switch
                .checked=${r}
                @change=${a=>this._toggleSection(i,a.target.checked)}
              >${f(this.hass,`editor.show_${i}`)}</ha-switch>
            </div>
          `})}
      </div>
    `:d}_memoryGroup(e){if(!(e.memory.length>0&&this._config?.show_memory!==!1))return d;let i=e.memory.some(r=>r.save),n=e.memory.length>1;return!i&&!n?d:h`
      <div class="group">
        <div class="group-title">
          ${f(this.hass,"editor.memory_group")}
        </div>
        ${i?h`<div class="row">
                <ha-switch
                  .checked=${this._config?.memory_save!==!1}
                  @change=${r=>this._setMemorySave(r.target.checked)}
                >${f(this.hass,"editor.memory_save")}</ha-switch>
              </div>`:d}
        ${n?h`<div class="sub">
                <div class="sub-label">
                  ${f(this.hass,"editor.memory_slots")}
                </div>
                ${e.memory.map(r=>h`
                    <div class="row">
                      <ha-checkbox
                        .checked=${this._slotChecked(r.slot)}
                        @change=${a=>this._toggleSlot(e,r.slot,a.target.checked)}
                      >${this._slotLabel(r)}</ha-checkbox>
                    </div>
                  `)}
              </div>`:d}
      </div>
    `}_tapToMoveToggle(){return h`<div class="row">
        <ha-switch .checked=${this._config?.tap_to_move===!0}
          @change=${e=>this._setOption("tap_to_move",e.target.checked||void 0)}
        >${f(this.hass,"editor.tap_to_move")}</ha-switch>
      </div>
      <p class="hint">${f(this.hass,"editor.tap_to_move_hint")}</p>`}_motorsGroup(e){return this._config?.show_motors===!1||!this._presentKeys(e).includes("motors")?d:h`<div class="group">
      <div class="group-title">${f(this.hass,"editor.motors_group")}</div>
      ${this._tapToMoveToggle()}
    </div>`}_setOption(e,t){this._emit({...this._cfg,[e]:t})}_compactToggle(e,t){return h`<div class="row">
      <ha-switch .checked=${this._config?.[e]??t}
        @change=${i=>this._setOption(e,i.target.checked)}
      >${f(this.hass,e==="show_connection"?"editor.compact_connection":`editor.${e}`)}</ha-switch>
    </div>`}_compactGroup(){let e=this._config,t=I(this.hass,e.device_id),i=t.find(l=>l.key===(e.default_target??"both")),{options:n,selected:r}=St(this.hass,t,i,e.compact_actions),a=[...r,...n.map(l=>l.entityId).filter(l=>!r.includes(l))];return h`
      <div class="group">
        <div class="group-title">${f(this.hass,"editor.compact_appearance")}</div>
        ${this._compactToggle("show_header",!0)}
        ${this._compactToggle("show_graphic",!0)}
        ${this._graphicOptions()}
        <label class="row"><span class="label">${f(this.hass,"editor.compact_labels")}</span>
          <select .value=${e.compact_labels??"angles"}
            @change=${l=>this._setOption("compact_labels",l.target.value)}>
            ${["angles","names","none"].map(l=>h`
              <option value=${l}>${f(this.hass,`editor.labels_${l}`)}</option>`)}
          </select>
        </label>
        ${this._compactToggle("animate",!0)}
        ${this._compactToggle("open_dialog",!1)}
        ${e.open_dialog?h`<div class="recipes">
          <button @click=${()=>{this._editingDialog=!0}}>
            ${f(this.hass,"editor.configure_dialog")}
          </button>
        </div>`:d}
        <label class="row path-row"><span class="label">${f(this.hass,"editor.navigation_path")}</span>
          <input type="text" .value=${e.navigation_path??""} placeholder="/dashboard/bed"
            @change=${l=>this._setOption("navigation_path",l.target.value||void 0)}>
        </label>
      </div>
      <div class="group">
        <div class="group-title">${f(this.hass,"editor.compact_controls")}</div>
        ${t.length>1||!i?h`
          ${this._compactToggle("show_side_selector",!0)}
          <label class="row"><span class="label">${f(this.hass,"editor.default_target")}</span>
            <select .value=${e.default_target??"both"}
              @change=${l=>this._setOption("default_target",l.target.value)}>
              ${i?d:h`<option value=${e.default_target}>${f(this.hass,"compact.target_missing")}</option>`}
              ${t.map(l=>h`<option value=${l.key}>${l.label}</option>`)}
            </select>
          </label>`:d}
        ${this._compactToggle("show_motors",!1)}
        ${e.show_motors===!0?this._tapToMoveToggle():d}
        ${this._compactToggle("show_lighting",!1)}
        ${this._compactToggle("show_connection",!1)}
        <p class="hint">${f(this.hass,"editor.compact_stop_hint")}</p>
      </div>
      <div class="group">
        <div class="group-title">${f(this.hass,"editor.compact_actions")}</div>
        <p class="hint">${f(this.hass,"editor.compact_actions_hint")}</p>
        <div class="recipes">
          <button @click=${()=>this._setOption("compact_actions",void 0)}>${f(this.hass,"editor.actions_auto")}</button>
          <button @click=${()=>this._setOption("compact_actions",[])}>${f(this.hass,"editor.labels_none")}</button>
        </div>
        ${a.map(l=>{let c=n.find(b=>b.entityId===l),u=r.includes(l),p=r.indexOf(l),g=b=>{let v=[...r];[v[p],v[p+b]]=[v[p+b],v[p]],this._setOption("compact_actions",v)};return h`<div class="row">
            <ha-checkbox .checked=${u} @change=${b=>this._setOption("compact_actions",b.target.checked?[...r,l]:r.filter(v=>v!==l))}
            >${S(this.hass,c.entityId)}</ha-checkbox>
            <button class="icon-btn" ?disabled=${!u||p===0}
              aria-label=${f(this.hass,"editor.move_up")} @click=${()=>g(-1)}>↑</button>
            <button class="icon-btn" ?disabled=${!u||p===r.length-1}
              aria-label=${f(this.hass,"editor.move_down")} @click=${()=>g(1)}>↓</button>
          </div>`})}
      </div>`}_layoutGroup(){return h`<div class="group">
      <label class="row"><span class="label">${f(this.hass,"editor.layout")}</span>
        <select .value=${this._config?.layout??"full"}
          @change=${e=>this._setOption("layout",e.target.value)}>
          <option value="full">${f(this.hass,"editor.layout_full")}</option>
          <option value="compact">${f(this.hass,"editor.layout_compact")}</option>
        </select>
      </label>
      <p class="hint">${f(this.hass,"editor.recipe_hint")}</p>
      <div class="recipes">${wi.map(e=>h`
        <button @click=${()=>this._emit({...ki(this._config,e)})}>
          ${f(this.hass,`editor.recipe_${e}`)}
        </button>`)}</div>
    </div>`}_graphicOptions(){let e=this._config;if(!this.hass||e.show_graphic===!1)return d;let t=I(this.hass,e.device_id),i=t.map(c=>c.bed),n=t.length>1?t.filter(c=>c.key!=="both"):t,r=c=>Te(c.bed,this.hass,{...e,show_percentage_graphic:!0}).graphic;if(!(e.layout==="compact"?n.every(r):t.some(r)))return d;let l=i.some(c=>c.motors.some(u=>u.key==="lumbar"));return h`
      ${this._compactToggle("show_graphic_labels",!0)}
      ${this._compactToggle("show_percentage_graphic",!1)}
      ${l||e.show_lumbar_graphic?this._compactToggle("show_lumbar_graphic",!1):d}
    `}_graphicGroup(){let e=this._graphicOptions();return e===d?d:h`<div class="group">
      <div class="group-title">${f(this.hass,"editor.graphic_group")}</div>
      ${e}
    </div>`}render(){if(!this.hass||!this._config)return d;let e=this._bed();return h`
      ${this._editingDialog?h`<div class="group">
        <div class="group-title">${f(this.hass,"editor.dialog_configuration")}</div>
        <p class="hint">${f(this.hass,"editor.dialog_configuration_hint")}</p>
        <div class="recipes"><button @click=${()=>{this._editingDialog=!1}}>
          ${f(this.hass,"editor.back_to_compact")}
        </button></div>
      </div>`:d}
      <ha-form
        .hass=${this.hass}
        .data=${{device_id:this._config.device_id,name:this._config.name}}
        .schema=${this._deviceSchema()}
        .computeLabel=${this._computeLabel}
        @value-changed=${this._deviceChanged}
      ></ha-form>
      ${this._editingDialog?d:this._layoutGroup()}
      ${this._config.layout==="compact"?this._compactGroup():h`
        ${this._graphicGroup()}
        ${e?this._motorsGroup(e):d}
        ${e?this._sectionsGroup(e):d}
        ${e?this._memoryGroup(e):d}
      `}
    `}};ie.styles=fe`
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
  `,R([ce({attribute:!1})],ie.prototype,"hass",2),R([P()],ie.prototype,"_rootConfig",2),R([P()],ie.prototype,"_editingDialog",2);je("adjustable-bed-card-editor",ie);var ro=new Set(["back","legs","head","feet"]),A=class extends D{constructor(){super(...arguments);this._activePairedPane="both";this._synchronizationFailed=!1;this._tapRevision=0;this._detailsOpen=!1;this._watched=[];this._awaitingState=[];this._compactStopTargets=new Map;this._hold=new Pe({pulse:(e,t)=>Ze(this.hass,e,t),lease:(e,t,i,n)=>{let r=At(this.hass,e,t,i);return r&&n&&L(e,t)&&this._retireCompactTargets(e,t),r},releaseLease:(e,t,i,n)=>{Pt(this.hass,e,t,i,n)},cancelHold:e=>this._call("adjustable_bed","cancel_hold",e),stopCover:(e,t)=>this._stopCompactTarget(e,t??e),stopBed:e=>{e&&this._stopCompactTarget(e)},changed:()=>{this._tapRevision++}});this._focusLossCleanup=null;this._windowPointerEnd=e=>{this._hold.endActiveFromPointer(e.pointerId,e.type==="pointercancel"||e.button===0,e.type==="pointercancel")};this._windowKeyUp=e=>{(e.key==="Enter"||e.key===" ")&&this._hold.endKeyboard(void 0,void 0,e.key)};this._navigate=()=>{let e=Xe(this._config?.navigation_path);e&&(this._hold.abandon(),history.pushState(null,"",e),window.dispatchEvent(new CustomEvent("location-changed",{detail:{replace:!1}})))};this._openDetails=async()=>{if(!this._config?.open_dialog){this._navigate();return}this._hold.abandon(),this._detailsCard||(this._detailsCard=document.createElement(this.localName),this._detailsCard.setConfig(qe({...this._config,default_target:this._activePairedPane}))),this._detailsCard.hass=this.hass,this._detailsOpen=!0,await this.updateComplete;let e=this.renderRoot.querySelector(".bed-details-dialog");e&&!e.open&&e.showModal()};this._closeDetails=()=>{if(!this._detailsOpen&&!this._detailsCard)return;let e=this.renderRoot.querySelector(".bed-details-dialog");e?.open&&e.close(),this._detailsOpen=!1,this._detailsCard=void 0};this._detailsBackdrop=e=>{if(e.target!==e.currentTarget)return;let t=e.currentTarget.getBoundingClientRect();(e.clientX<t.left||e.clientX>t.right||e.clientY<t.top||e.clientY>t.bottom)&&this._closeDetails()};this._openSettings=()=>{this._hold.abandon(),history.pushState(null,"","/config/integrations/integration/adjustable_bed"),window.dispatchEvent(new CustomEvent("location-changed",{detail:{replace:!1}}))};this._closeEstimateDialog=()=>{let e=this.renderRoot?.querySelector?.("dialog.estimate-dialog");e?.open&&e.close();let t=this._estimateDialog;t?.kind==="reference"&&t.phase==="lowering"&&this._stopEstimate(t.ctx),this._estimateDialog=void 0}}connectedCallback(){super.connectedCallback(),this._removeHoldLifecycle=Ot(this._hold,document,window),window.addEventListener("pointerup",this._windowPointerEnd),window.addEventListener("pointercancel",this._windowPointerEnd),window.addEventListener("keyup",this._windowKeyUp),this._focusLossCleanup=Lt(window,document,()=>document.visibilityState==="hidden",()=>this._hold.releaseOnFocusLoss())}static async getConfigElement(){return document.createElement("adjustable-bed-card-editor")}static getStubConfig(e){return{type:"custom:adjustable-bed-card",device_id:e?Object.values(e.entities).find(i=>i.platform===z)?.device_id:void 0}}setConfig(e){if(!e)throw new Error("Invalid configuration");this._detailsOpen&&this._closeDetails(),this._config&&(this._hold.abandon(),this._compactStopTargets.size>0&&this._stopCompact()),(e.device_id!==this._config?.device_id||e.default_target!==this._config?.default_target)&&(this._activePairedPane=e.default_target??"both"),this._config=e}getCardSize(){if(this._config?.layout!=="compact")return this._fullCardSize();let e=this._config;return Math.ceil((24+(e.show_header!==!1?36:0)+(e.show_graphic!==!1?150:0)+(e.compact_labels!=="none"?40:0)+(e.compact_actions?.length===0?0:110)+(e.show_motors===!0?180:0)+(e.show_lighting===!0?70:0)+(e.show_connection===!0?50:0))/50)}_fullCardSize(){let e=this._config,t=this.hass;if(!e||!t)return 8;let i=I(t,e.device_id).map(r=>r.bed),n=r=>N.filter(a=>e[`show_${a}`]!==!1&&Te(r,t,e)[a]).reduce((a,l)=>a+(l==="graphic"?3:l==="motors"?1+r.motors.length:2),0);return(i.length>1?2:1)+Math.max(0,...i.map(n))}getGridOptions(){return{columns:this._config?.layout==="compact"?6:12,min_columns:6,rows:"auto"}}disconnectedCallback(){window.removeEventListener("pointerup",this._windowPointerEnd),window.removeEventListener("pointercancel",this._windowPointerEnd),window.removeEventListener("keyup",this._windowKeyUp),this._focusLossCleanup?.(),this._focusLossCleanup=null,this._removeHoldLifecycle?.(),this._removeHoldLifecycle=void 0,super.disconnectedCallback(),this._hold.abandon(),this._closeEstimateDialog(),this._closeDetails()}shouldUpdate(e){if(e.has("_config")||e.has("_detailsOpen")||e.has("_saveModeFor")||e.has("_activePairedPane")||e.has("_synchronizingTo")||e.has("_synchronizationFailed")||e.has("_estimateDialog")||e.has("_savedEditFor")||e.has("_tapRevision")||!e.has("hass")||!this.hass)return!0;let t=e.get("hass");if(!t||t.entities!==this.hass.entities||t.devices!==this.hass.devices||t.formatEntityName!==this.hass.formatEntityName)return!0;for(let i of[...this._watched,...this._awaitingState])if(t.states[i]!==this.hass.states[i])return!0;return!1}render(){if(!this.hass||!this._config)return d;if(!this._config.device_id)return this._notice("card.no_device");let e=this.hass.devices??{};if(Object.keys(e).length>0&&!e[this._config.device_id])return this._notice("card.device_missing");let t=this.hass.states;this._awaitingState=Object.values(this.hass.entities).filter(c=>c.platform===z&&!t[c.entity_id]).map(c=>c.entity_id);let i=De(this.hass,this._config.device_id),n=ue(this.hass,i);if(i&&n.length)return this._renderPaired(i,n);if(this._config.device_id&&Le(this.hass,this._config.device_id))return this._renderSingleAddressPaired(this._config.device_id);let r=H(this.hass,this._config.device_id);if(this._watched=this._collectWatched(r),W(r))return this._notice("card.no_entities");if(this._config.layout==="compact")return this._renderCompact(this._config.device_id,[{key:"both",label:this._title(),bed:r}],!1);let a=this._config.device_id,l={deviceId:a,paired:!1,sides:[{key:"bed",deviceId:a,label:this._title(),motors:r.motors}],savedPositions:r.savedPositions};return h`
      <ha-card>
        ${this._header(r)}
        ${this._renderSections(r,"theme",void 0,void 0,void 0,l)}
        ${this._estimateDialogTemplate()}
      </ha-card>
    `}_renderSections(e,t="theme",i,n,r,a){let l=this._config,c={graphic:()=>l.show_graphic!==!1?i??this._graphic(e,t):d,motors:()=>l.show_motors!==!1?this._motors(e,n,r,a):d,firmness:()=>l.show_firmness!==!1?this._firmness(e):d,presets:()=>l.show_presets!==!1?this._presets(e):d,saved_positions:()=>l.show_saved_positions!==!1&&a?this._savedPositions(a):d,memory:()=>l.show_memory!==!1?this._memory(e):d,lighting:()=>l.show_lighting!==!1?this._lighting(e):d,massage:()=>l.show_massage!==!1?this._massage(e):d,utility:()=>l.show_utility!==!1?this._utility(e):d,climate:()=>l.show_climate!==!1?this._climate(e):d,connection:()=>l.show_connection!==!1?this._connection(e):d};return this._orderedSections().map(u=>c[u]?.()??d)}_renderPaired(e,t){let i=this.hass,n=H(i,e),r=t.map((g,b)=>({key:g,label:j(i,g)??g,shortLabel:jt(j(i,g)??g,j(i,e)),bed:H(i,g),graphicTone:b===0?"left":"right",synchronizationTarget:{deviceId:g}}));se(n,r.map(g=>g.bed));let a=r.flatMap(g=>g.bed.stop?[g.bed.stop]:[]),l=n.stop,c=[...new Set([...l?[l]:[],...a])],u=r.map((g,b)=>({key:this._estimateSideKey(g.bed,b),deviceId:g.key,label:g.label,motors:g.bed.motors})),p=[{key:"both",label:f(i,"card.both_sides"),bed:n,stopScope:c,remainingStopIds:a,estimate:{deviceId:e,side:"both",paired:!0,sides:u,savedPositions:n.savedPositions,matchSides:n.matchSides}},...r.map((g,b)=>({...g,stopScope:g.bed.stop?[g.bed.stop]:[],estimate:{deviceId:g.key,paired:!0,sides:[u[b]],savedPositions:n.savedPositions}}))];return this._watched=[n,...r.map(g=>g.bed)].flatMap(g=>this._collectWatched(g)),W(n)&&r.every(g=>W(g.bed))?this._notice("card.no_entities"):this._renderPairedCard(e,p)}_renderSingleAddressPaired(e){let t=this.hass,i={both:H(t,e,"both"),left:H(t,e,"left"),right:H(t,e,"right")};se(i.both,[i.left,i.right]);let n=[i.left.stop,i.right.stop].filter(r=>r!==void 0);return this._watched=Object.values(i).flatMap(r=>this._collectWatched(r)),Object.values(i).every(r=>W(r))?this._notice("card.no_entities"):this._renderPairedCard(e,[{key:"both",label:f(t,"card.both_sides"),bed:i.both,stopScope:[...new Set([i.both.stop,...n].filter(r=>r!==void 0))],remainingStopIds:n},{key:"left",label:f(t,"card.left_side"),bed:i.left,graphicTone:"left",stopScope:i.left.stop?[i.left.stop]:[],synchronizationTarget:{deviceId:e,side:"left"}},{key:"right",label:f(t,"card.right_side"),bed:i.right,graphicTone:"right",stopScope:i.right.stop?[i.right.stop]:[],synchronizationTarget:{deviceId:e,side:"right"}}])}_renderPairedCard(e,t){if(this._config?.layout==="compact")return this._renderCompact(e,t,!0);let i=t.filter(l=>!W(l.bed)),n=i.find(l=>l.key===this._activePairedPane)??i[0],r=i.filter(l=>l.key!=="both"),a=n.key==="both";return h`
      <ha-card class="paired-card">
        ${this._header(n.bed,e)}
        <div
          class="pane-tabs"
          role="tablist"
          style=${`--pane-count:${i.length}`}
          @keydown=${l=>this._paneTabKey(l,i,n.key)}
        >
          ${i.map((l,c)=>h`
              <button
                class="pane-tab side-${l.graphicTone??"theme"} ${l.key===n.key?"active":""}"
                role="tab"
                id=${`pane-tab-${c}`}
                aria-controls="pane-panel"
                aria-selected=${l.key===n.key?"true":"false"}
                aria-label=${l.label}
                tabindex=${l.key===n.key?"0":"-1"}
                @click=${()=>this._selectPairedPane(l.key)}
              >
                ${l.graphicTone?h`<span class="dual-swatch" aria-hidden="true"></span>`:d}
                <span>${this._paneTabLabel(l)}</span>
              </button>
            `)}
        </div>
        <div class="pane" role="tabpanel" id="pane-panel"
          aria-labelledby=${`pane-tab-${i.indexOf(n)}`}>
          ${this._renderSections(n.bed,n.graphicTone,a?this._pairedOverview(r):void 0,n.stopScope,n.remainingStopIds,n.estimate)}
          ${a&&this._config?.show_lighting!==!1?this._combinedLighting(n.bed,r):d}
          ${a&&this._config?.show_connection!==!1?this._combinedBluetooth(r):d}
        </div>
        ${this._estimateDialogTemplate()}
      </ha-card>
    `}_paneTabLabel(e){return e.key==="both"?f(this.hass,"card.both"):e.shortLabel??e.label}_paneTabKey(e,t,i){let n=t.findIndex(c=>c.key===i),r=getComputedStyle(this).direction==="rtl",a={ArrowRight:r?-1:1,ArrowLeft:r?1:-1}[e.key],l=a!==void 0?(n+a+t.length)%t.length:e.key==="Home"?0:e.key==="End"?t.length-1:void 0;l!==void 0&&(e.preventDefault(),this._selectPairedPane(t[l].key),this.updateComplete.then(()=>this.renderRoot.querySelector(`#pane-tab-${l}`)?.focus()))}_renderCompact(e,t,i){let n=this._config,r=t.find(y=>y.key===this._activePairedPane),a=r?.bed,l=a?de(this.hass,a,n.compact_actions):[],c=n.show_motors===!0&&a?a.motors.filter(y=>y.cover||y.up||y.down||y.position):[],u=l.length>0||c.length>0||n.show_lighting===!0,p=n.compact_actions?.length!==0||n.show_motors===!0||n.show_lighting===!0,g=i?t.filter(y=>y.key!=="both"):t,b=!!a&&Ce(a).length>0,v=l.length>0||c.length>0,k=n.open_dialog||Xe(n.navigation_path);return h`
      <ha-card class="compact-card ${p?"":"compact-glance"} ${n.animate===!1?"no-animation":""}">
        ${n.show_header!==!1?h`
          <div class="compact-header">
            <span class="title">${this._title(e)}</span>
            ${k?h`<button class="compact-open" @click=${this._openDetails}
              aria-label=${f(this.hass,"compact.open")}>
              <ha-icon icon="mdi:open-in-new"></ha-icon>
            </button>`:d}
          </div>`:d}
        ${i&&p?n.show_side_selector!==!1?h`
          <div class="pane-tabs compact-tabs" role="group"
            style=${`--pane-count:${t.filter(y=>!W(y.bed)).length}`}
            aria-label=${f(this.hass,"compact.target")}>
            ${t.filter(y=>!W(y.bed)).map(y=>h`
              <button class="pane-tab side-${y.graphicTone??"theme"} ${y.key===r?.key?"active":""}"
                aria-pressed=${y.key===r?.key?"true":"false"}
                aria-label=${y.label}
                title=${y.label}
                @click=${()=>this._selectPairedPane(y.key)}>
                ${y.graphicTone?h`<span class="dual-swatch" aria-hidden="true"></span>`:d}
                <span class="compact-tab-label">${this._paneTabLabel(y)}</span>
              </button>`)}
          </div>`:h`<div class="compact-target">
            ${r?f(this.hass,"compact.target_fixed",{side:r.label}):f(this.hass,"compact.target_missing")}
          </div>`:d}
        ${n.show_graphic!==!1?this._compactGraphic(g):d}
        ${this._compactReadouts(g)}
        ${!r&&p?h`<div class="hint" role="status">
          ${f(this.hass,"compact.target_missing")}</div>`:d}
        ${c.length?h`<div class="rows compact-motors">
          ${c.map(y=>y.cover||y.up||y.down?this._motorRow(y,a?.stop,!0,r?.stopScope,r?.remainingStopIds):this._moreInfoRow(y.position))}
        </div>`:d}
        ${l.length||v||this._compactStopTargets.size?h`
          <div class="tiles compact-actions">
            ${l.map(({entityId:y})=>h`<button class="tile"
              ?disabled=${!b||!this._available(y)}
              @click=${()=>this._compactRecall(y,a)}>
              ${this._icon(y)}<span class="tile-label">${S(this.hass,y)}</span>
            </button>`)}
            <button class="tile compact-stop"
              ?disabled=${!b&&this._compactStopTargets.size===0}
              @click=${()=>this._stopCompact(a)}>
              <ha-icon icon="mdi:stop"></ha-icon>
              <span class="tile-label">${f(this.hass,"action.stop")}</span>
            </button>
          </div>`:d}
        ${n.show_lighting===!0&&a?h`
          ${this._lighting(a)}
          ${i&&r?.key==="both"?this._combinedLighting(a,g):d}
        `:d}
        ${n.show_connection===!0?i&&r?.key==="both"?this._combinedBluetooth(g):h`<div class="compact-connections">
          ${g.map(y=>{let E=this._connectionStatus(y.bed);return E?h`<span>${this._connectionDot(y.bed)}
              ${y.label}: ${f(this.hass,`status.${E}`)}</span>`:d})}
        </div>`:d}
        ${!u&&n.show_graphic===!1&&n.compact_labels==="none"&&n.show_header===!1&&n.show_connection!==!0?h`<div class="hint">${this._title(e)}</div>`:d}
        ${this._estimateDialogTemplate()}
      </ha-card>
      ${this._detailsOpen?h`<dialog class="bed-details-dialog" aria-label=${this._title(e)}
        @close=${this._closeDetails} @click=${this._detailsBackdrop}>
        <div class="bed-details-heading">
          <strong>${this._title(e)}</strong>
          <button class="bed-details-close" @click=${this._closeDetails}
            aria-label=${f(this.hass,"action.close")}>✕</button>
        </div>
        <div class="bed-details-content">${this._detailsCard}</div>
      </dialog>`:d}`}_compactGraphic(e){let t=e.map(p=>this._graphicState(p.bed)),i=t[0],n=t[1],r=t.length>0&&t.every(p=>p!==void 0),a=e.map((p,g)=>`${p.label}: ${t[g]?this._positionSummary(t[g]):f(this.hass,"compact.no_position")}`).join(". "),l=r&&i?n?mt({left:i,right:n}):ut({...i,upper:{...i.upper,label:i.middle?i.upper.label:void 0},lower:{...i.lower,label:i.middle?i.lower.label:void 0}}):h`<div class="compact-no-position"><ha-icon icon="mdi:bed-outline"></ha-icon>
          <span>${f(this.hass,"compact.no_position")}</span></div>`,c=this._config?.show_percentage_graphic===!0&&r&&t.some(p=>p?.estimated)?gt(e.flatMap(p=>le(this.hass,p.bed.motors))):void 0,u=h`${l}${c?h`<span class="estimate-chip chip-${c}
      compact-estimate-chip">${this._t(`estimate.chip_${c}`)}</span>`:d}`;return this._config?.open_dialog||Xe(this._config?.navigation_path)?h`<button class="compact-graphic" @click=${this._openDetails}
          aria-label="${f(this.hass,"compact.open")}. ${a}">${u}</button>`:h`<div class="compact-graphic" role="img" aria-label=${a}>${u}</div>`}_compactReadouts(e){let t=this._config?.compact_labels??"angles";return t==="none"?d:h`<div class="compact-readouts ${t==="names"?"compact-names":""}">
      ${e.map(i=>h`<div class="side-${i.graphicTone??"theme"}">
        <span class="compact-side-name" title=${i.label}>
          <span class="dual-swatch" aria-hidden="true"></span>
          <span class="compact-side-label" aria-hidden="true">${i.shortLabel??i.label}</span>
          <span class="visually-hidden">${i.label}</span>
        </span>
        ${t==="angles"?h`<span class="compact-position"
          title=${Ue(i.bed.motors,this._config?.show_lumbar_graphic===!0).map(n=>`${this._motorName(n)} ${this._compactReadout(n)??"?"}`).join(" \xB7 ")}
        >${Ue(i.bed.motors,this._config?.show_lumbar_graphic===!0).filter(n=>n.angle||n.position||n.cover||n.estimate).map(n=>this._compactReadout(n)??"?").join(" / ")||f(this.hass,"compact.no_position")}</span>`:d}
      </div>`)}
    </div>`}_compactReadout(e){return e.angle||e.position||!e.estimate?this._readout(e):vt(Ee(this.hass,e),!0,(t,i)=>this._t(t,i))?.readout??"?"}_available(e){let t=this._state(e)?.state;return t!==void 0&&t!=="unavailable"}_compactRecall(e,t){this._hold.abandon(),Ce(t).forEach(i=>this._retainCompactTarget(i)),this._press(e),this.requestUpdate()}_stopCompact(e){let t=[...new Set([...e?Ce(e):[],...this._compactStopTargets.keys()])];this._hold.cancelForStopScope(t);for(let i of t)this._compactStopTargets.has(i)||this._retainCompactTarget(i);for(let i of this._compactStopTargets.keys())this._stopCompactTarget(i,i,e!==void 0);this._compactStopTargets.size&&this.requestUpdate()}_stopCompactTarget(e,t=e,i=!1){let n=this._compactStopTargets.get(t),r=this.hass;if(!r||n?.pending&&!i)return;n&&n.pending++;let a=e.startsWith("cover.");r.callService(a?"cover":"button",a?"stop_cover":"press",{entity_id:e}).then(()=>{n!==void 0&&this._compactStopTargets.get(t)===n&&(this._compactStopTargets.delete(t),this.requestUpdate())}).catch(()=>{}).finally(()=>{n&&n.pending--})}_retainCompactTarget(e){this._compactStopTargets.set(e,{target:O(this.hass,e),pending:0})}_selectPairedPane(e){this._activePairedPane!==e&&(this._hold.endTap(),this._activePairedPane=e,this._saveModeFor=void 0,this._savedEditFor=void 0,this._synchronizationFailed=!1)}_connectionStatus(e){if(!e.connectivity)return;let t=this._state(e.connectivity);return t?.attributes?.state_detail==="connecting"?"connecting":t?.state==="on"?"connected":t?.attributes?.state_detail==="idle"?"idle":"disconnected"}_connectionDot(e){let t=this._connectionStatus(e);return t?h`<span
      class="connection-dot ${t}"
      title=${f(this.hass,`status.${t}`)}
    ></span>`:d}_pairedOverview(e){let t=e.map(r=>({pane:r,graphic:this._graphicState(r.bed)})).filter(r=>r.graphic!==void 0);if(t.length<2)return d;let[i,n]=t;return h`
      <div class="graphic dual-graphic">
        ${mt({left:i.graphic,right:n.graphic})}
      </div>
      <div class="dual-readouts">
        ${[i,n].map(({pane:r,graphic:a},l)=>h`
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
      ${this._synchronizeSelector(i.pane,n.pane)}
    `}_synchronizeSelector(e,t){if(!e.synchronizationTarget||!t.synchronizationTarget)return d;let i=this._synchronizationPlan(e.bed,t.bed),n=this._synchronizationPlan(t.bed,e.bed);if(i.length===0&&n.length===0)return d;let r=this._synchronizingTo!==void 0;return h`
      <div class="dual-sync-row">
        <ha-icon icon="mdi:sync"></ha-icon>
        <span class="dual-sync-label">${f(this.hass,"sync.label")}</span>
        <div class="dual-sync-actions">
          <button
            class="dual-sync-btn side-left ${this._synchronizingTo==="left"?"is-active":""}"
            aria-label="${f(this.hass,"sync.label")} ${e.label}"
            aria-busy=${this._synchronizingTo==="left"?"true":"false"}
            ?disabled=${r||i.length===0}
            @click=${()=>void this._synchronizePositions(e,t,"left")}
          >
            ${this._synchronizingTo==="left"?h`<ha-icon class="dual-sync-spinner" icon="mdi:loading"></ha-icon>`:h`<span class="dual-swatch"></span>`}
            <span>${e.label}</span>
          </button>
          <button
            class="dual-sync-btn side-right ${this._synchronizingTo==="right"?"is-active":""}"
            aria-label="${f(this.hass,"sync.label")} ${t.label}"
            aria-busy=${this._synchronizingTo==="right"?"true":"false"}
            ?disabled=${r||n.length===0}
            @click=${()=>void this._synchronizePositions(e,t,"right")}
          >
            ${this._synchronizingTo==="right"?h`<ha-icon class="dual-sync-spinner" icon="mdi:loading"></ha-icon>`:h`<span class="dual-swatch"></span>`}
            <span>${t.label}</span>
          </button>
        </div>
      </div>
      ${this._synchronizationFailed?h`<div class="dual-sync-error" role="status">
            <ha-icon icon="mdi:alert-circle-outline"></ha-icon>
            <span>${f(this.hass,"sync.incomplete")}</span>
          </div>`:d}
    `}_synchronizationPlan(e,t){let i=new Map(t.motors.map(a=>[a.key,a])),n=e.motors.filter(a=>ro.has(a.key)&&i.has(a.key)&&this._hasPositionFeedback(a)&&this._hasPositionFeedback(i.get(a.key)));if(n.length===0)return[];let r=n.map(a=>({motor:a.key,position:this._angle(a)}));return r.some(a=>a.position===void 0)||n.some(a=>this._angle(i.get(a.key))===void 0)?[]:r}_hasPositionFeedback(e){return e.angle!==void 0||e.position!==void 0}async _synchronizePositions(e,t,i){if(this._synchronizingTo||!this.hass)return;let n=i==="left"?e:t,r=i==="left"?t:e,a=r.synchronizationTarget;if(!a)return;let l=this._synchronizationPlan(n.bed,r.bed);if(l.length!==0){this._synchronizingTo=i,this._synchronizationFailed=!1;try{await this.hass.callService(z,"set_positions",{device_id:[a.deviceId],positions:l,...a.side?{side:a.side}:{}})}catch{this._synchronizationFailed=!0}finally{this._synchronizingTo=void 0}}}_positionSummary(e){return(e.upperMotor===e.lowerMotor?[e.upperMotor]:[e.upperMotor,...e.middleMotor?[e.middleMotor]:[],e.lowerMotor]).map(i=>{let n=this._readout(i);return n?`${this._motorName(i)} ${n}`:this._motorName(i)}).join(" \xB7 ")}_combinedLighting(e,t){if(this._hasLighting(e))return d;if(t.some(({bed:p})=>this._usesLightToggleFallback(p)))return d;let i=t.map(p=>this._mainLight(p.bed)).filter(p=>p!==void 0);if(i.length===0)return d;let n=i.filter(p=>this._state(p)?.state==="on").length,r=n===i.length,a=n>0,l=r?"combined.on":a?"combined.mixed":"combined.off",c=f(this.hass,"combined.lights");if(i.some(p=>{let g=this._state(p);return g?.attributes.assumed_state===!0||g?.state!=="on"&&g?.state!=="off"})){let p=this._t("action.off"),g=this._t("action.on");return h`
        ${this._heading("section.lighting")}
        <div class="entity-row combined-entity-row" role="group" aria-label=${c}>
          <ha-icon class="icon" icon="mdi:lightbulb-group-outline"></ha-icon>
          <div class="entity-row-text">
            <span>${c}</span>
          </div>
          <button class="dialog-btn" aria-label=${`${c}: ${p}`}
            @click=${()=>this._setEntities(i,!1)}>${p}</button>
          <button class="dialog-btn" aria-label=${`${c}: ${g}`}
            @click=${()=>this._setEntities(i,!0)}>${g}</button>
        </div>
      `}return h`
      ${this._heading("section.lighting")}
      <div class="entity-row combined-entity-row">
        <ha-icon
          class="icon ${a?"active":""}"
          icon="mdi:lightbulb-group-outline"
        ></ha-icon>
        <div class="entity-row-text">
          <span>${c}</span>
          <span class="secondary">${f(this.hass,l)}</span>
        </div>
        <button
          class="toggle ${a?"on":""} ${a&&!r?"mixed":""}"
          role="switch"
          aria-label=${c}
          aria-checked=${r?"true":"false"}
          @click=${()=>this._setEntities(i,!r)}
        >
          <span class="knob"></span>
        </button>
      </div>
    `}_combinedBluetooth(e){let t=e.filter(i=>i.bed.connectivity).map(i=>({pane:i,entityId:i.bed.connectivity}));return t.length===0?d:h`
      ${this._heading("section.bluetooth")}
      <div class="bluetooth-grid">
        ${t.map(({pane:i,entityId:n})=>{let r=this._connectionStatus(i.bed),l=this._state(n)?.attributes.rssi;return h`
            <div class="bluetooth-receiver" role="group" aria-label=${i.label}>
            <button
              class="bluetooth-status ${r}"
              @click=${()=>this._moreInfo(n)}
            >
              <ha-icon
                icon=${r==="connected"?"mdi:bluetooth-connect":r==="connecting"?"mdi:bluetooth-transfer":r==="idle"?"mdi:bluetooth":"mdi:bluetooth-off"}
              ></ha-icon>
              <span class="bluetooth-copy">
                <span>${i.label}</span>
                <span class="bluetooth-detail">
                  ${f(this.hass,`status.${r}`)}${typeof l=="number"?` \xB7 ${l} dBm`:""}
                </span>
              </span>
            </button>
            <div class="tiles">
              ${i.bed.connect?this._tile(i.bed.connect,()=>this._press(i.bed.connect),{icon:"mdi:bluetooth-connect",cls:"success"}):d}
              ${i.bed.disconnect?this._tile(i.bed.disconnect,()=>this._press(i.bed.disconnect),{icon:"mdi:bluetooth-off"}):d}
            </div>
            </div>
          `})}
      </div>
    `}_mainLight(e){return e.lights.light??e.lights.switch}_usesLightToggleFallback(e){let t=e.lights.toggle,i=this._mainLight(e);if(!i||!t||this._state(t)?.attributes.light_toggle_fallback!==!0)return!1;let n=this._state(i)?.state;return n!=="on"&&n!=="off"}_hasLighting(e){return me(e.lights)}_orderedSections(){let e=this._config?.section_order;if(!e?.length)return[...N];let t=new Set(N),i=e.filter(r=>t.has(r)),n=N.filter(r=>!i.includes(r));return[...i,...n]}_header(e,t){let i=this._connectionStatus(e),n={connected:{cls:"ok",icon:"mdi:bluetooth-connect",key:"status.connected"},connecting:{cls:"connecting",icon:"mdi:bluetooth-transfer",key:"status.connecting"},idle:{cls:"idle",icon:"mdi:bluetooth",key:"status.idle"},disconnected:{cls:"off",icon:"mdi:bluetooth-off",key:"status.disconnected"}};return h`
      <div class="header">
        <ha-icon class="header-icon" icon="mdi:bed-king-outline"></ha-icon>
        <span class="title">${this._title(t)}</span>
        ${i===void 0?d:h`
                <button
                  class="conn ${n[i].cls}"
                  @click=${()=>this._moreInfo(e.connectivity)}
                  title=${f(this.hass,n[i].key)}
                  aria-label=${f(this.hass,n[i].key)}
                >
                  <ha-icon icon=${n[i].icon}></ha-icon>
                </button>
              `}
      </div>
    `}_graphic(e,t="theme"){let i=this._graphicState(e);return i?h`
      <div class="graphic">
        ${ut(i,t)}
      </div>
    `:d}_graphicState(e){let t=this.hass;if(!t)return;let i=this._config?.show_percentage_graphic===!0,n=e.motors.filter(y=>{let E=y.angle??y.position,T=this._state(E??"")?.attributes.unit_of_measurement;return T==="\xB0"||i&&T==="%"}),r=n.length===0,a=y=>r?vt(Ee(t,y),i,(E,T)=>this._t(E,T)):bi(y,t,i),l=Se(r?e.motors.filter(y=>a(y)!==void 0):n);if(!l)return;let{upper:c,lower:u}=l,p=this._config?.show_lumbar_graphic===!0,g=p?e.motors.find(y=>y.key==="lumbar"):void 0,b=a(c),v=a(u);if(!b||!v)return;let k=!r&&e.motors.some(y=>{let E=y.cover?this._state(y.cover)?.state:void 0;return E==="opening"||E==="closing"});return{upperMotor:c,showLabels:this._config?.show_graphic_labels!==!1,stackLabels:i||p,lowerMotor:u,middleMotor:g,upper:{label:this._motorName(c),...b},lower:{label:this._motorName(u),...v},middle:g?{label:this._motorName(g),...a(g)}:void 0,moving:k,...r?{estimated:!0}:{}}}_motors(e,t,i,n){let r=t??(e.stop?[e.stop]:[]);if(!yt(e))return d;let a=Ue(e.motors,this._config?.show_lumbar_graphic===!0).filter(Ve),l=bt(e),c=a.length>0||l.length>0||!!e.synchro||!!e.controlSide||!!e.motorExtras?.length,u=n?this._contextEstimates(n):[];return h`
      ${n&&u.length?this._estimateAlertTemplate(n,u):d}
      ${c?this._positionHeading(u):d}
      ${n?.side==="both"?this._estimateOverview(n):d}
      ${e.controlSide?this._moreInfoRow(e.controlSide):d}
      ${e.synchro?this._toggleRow(e.synchro):d}
      ${e.motorExtras?.map(p=>p.startsWith("switch.")?this._switchRow(p):this._moreInfoRow(p))}
      ${a.length?h`<div class="rows">
              ${a.map(p=>this._motorRow(p,e.stop,!1,r,i))}
            </div>`:d}
      ${l.length?h`<div class="rows">
              ${l.map(p=>this._moreInfoRow(p.position))}
            </div>`:d}
      ${e.stop?h`<button class="stop-all" @click=${()=>pe(this._hold,e.stop,r,void 0,this.hass)} ?data-armed=${this._hold.tapMoving}>
              <ha-icon icon="mdi:stop"></ha-icon>
              <span>${f(this.hass,"action.stop_all")}</span>
            </button>`:d}
      ${e.extraStops?.map(p=>h`<button class="stop-all" @click=${()=>pe(this._hold,p,[...r,p],void 0,this.hass)} ?data-armed=${this._hold.tapMoving}>
        <ha-icon icon="mdi:stop"></ha-icon>
        <span>${S(this.hass,p)}</span>
      </button>`)}
    `}_firmness(e){return e.firmness.length===0?d:h`
      ${this._heading("section.firmness")}
      <div class="rows">${e.firmness.map(t=>this._moreInfoRow(t))}</div>
    `}_motorRow(e,t,i=!1,n,r){let a=this._hold.tapDirection(e),l=a?f(this.hass,`tap.moving_${a}`):this._readout(e),c=e.position??e.estimate,u=!!e.cover||!!t,p=h`
      <span>${this._motorName(e)}</span>
      ${l&&!i?h`<span class="readout ${a?"moving":""}">${l}</span>`:d}
    `;return h`
      <div class="row">
        ${c?h`<button
              class="row-label position-label"
              @click=${()=>this._moreInfo(c)}
            >${p}</button>`:h`<div class="row-label">${p}</div>`}
        <div class="control-group">
          ${i?this._motorDirection(e,"down",t,n,r):d}
          ${this._motorDirection(e,"up",t,n,r)}
          ${i?d:h`<button
            class="cg-btn"
            aria-label=${f(this.hass,"action.motor_stop",{motor:this._motorName(e)})}
            @click=${()=>this._motorStop(e,t,n)}
            ?disabled=${!u}
          >
            <ha-icon icon="mdi:stop"></ha-icon>
          </button>`}
          ${i?d:this._motorDirection(e,"down",t,n,r)}
        </div>
      </div>
    `}_motorDirection(e,t,i,n,r){let a=e.cover??e[t],l=!!e.cover||!!i,c=e.cover?this.hass?.states[e.cover]?.attributes.supported_features:void 0,p=typeof c=="number"&&(c&(t==="up"?1:2))===0,g=!a||p||!l&&!e.releaseButton||this._config?.layout==="compact"&&(!l||!this._available(a));if(!e.cover&&a&&this.hass?.states[a]?.attributes.requires_confirmation===!0)return h`
        <button class="cg-btn"
          aria-label=${f(this.hass,`action.motor_${t}`,{motor:this._motorName(e)})}
          @click=${()=>this._press(a)}
          ?disabled=${g}
        ><ha-icon icon=${`mdi:chevron-${t}`}></ha-icon></button>`;if(this._config?.tap_to_move===!0&&Rt(e,t)){let b=this._hold.tapDirection(e)===t;return h`
        <button class="cg-btn tap ${b?"moving":""}"
          aria-label=${f(this.hass,`action.motor_${t}`,{motor:this._motorName(e)})}
          aria-pressed=${b?"true":"false"}
          @keydown=${v=>{v.repeat&&(v.key==="Enter"||v.key===" ")&&v.preventDefault()}}
          @click=${()=>this._tapMove(e,t,i,n,r)}
          ?disabled=${g&&!b}
        ><ha-icon icon=${`mdi:chevron-${t}`}></ha-icon></button>`}return h`
      <button class="cg-btn"
        aria-label=${f(this.hass,`action.motor_${t}`,{motor:this._motorName(e)})}
        @pointerdown=${b=>this._startHold(b,e,t,i,n,r)}
        @pointerup=${b=>this._endPointerHold(b,e,i)}
        @pointercancel=${b=>this._endPointerHold(b,e,i)}
        @keydown=${b=>this._startHold(b,e,t,i,n,r)}
        @keyup=${b=>this._endKeyHold(b,e,i)}
        @blur=${()=>this._hold.endKeyboard(e,i,void 0,!0)}
        @click=${b=>this._activateWithoutPointer(b,e,t,i,n)}
        ?disabled=${g}
      ><ha-icon icon=${`mdi:chevron-${t}`}></ha-icon></button>`}_presets(e){return $t(e)?h`
      ${this._heading("section.presets")}
      <div class="tiles">
        ${e.presets.map(t=>this._actionTile(t,e.stop))}
        ${e.presetSaves.map(t=>this._actionTile(t))}
      </div>
    `:d}_utility(e){return kt(e)?h`
      ${this._heading("section.utility")}
      <div class="tiles">
        ${e.utility.map(t=>this._actionTile(t,e.stop))}
      </div>
      ${e.utilitySwitches?.map(t=>this._switchRow(t))}
      ${e.utilitySelects?.map(t=>this._moreInfoRow(t))}
      ${e.utilityNumbers?.map(t=>this._moreInfoRow(t))}
      ${e.utilityStates?.map(t=>this._moreInfoRow(t))}
    `:d}_actionTile(e,t,i=()=>this._press(e)){let n=Ht(this.hass,e);return n?this._heldActionTile(e,n,t):this._tile(e,i)}_heldActionTile(e,t,i){return h`<button class="tile held"
      aria-label=${S(this.hass,e)}
      @pointerdown=${n=>this._startHold(n,t,"up",i)}
      @pointerup=${n=>this._endPointerHold(n,t,i)}
      @pointercancel=${n=>this._endPointerHold(n,t,i)}
      @keydown=${n=>this._startHold(n,t,"up",i)}
      @keyup=${n=>this._endKeyHold(n,t,i)}
      @blur=${()=>this._endHold(t,i,!0)}
      @click=${n=>this._activateWithoutPointer(n,t,"up",i)}
      ?disabled=${!(i||t.releaseButton||L(t,"up"))||!this._available(e)}>
      ${this._icon(e)}
      <span class="tile-label">${S(this.hass,e)}</span>
    </button>`}_memory(e){let t=e.memory,i=this._config?.memory_slots;if(i&&i.length){let l=new Set(i.map(Number));t=t.filter(c=>l.has(c.slot))}if(t.length===0)return d;let n=this._config?.memory_save!==!1&&t.some(l=>l.save),r=t.map(l=>l.save??l.goto??String(l.slot)).join("|"),a=this._saveModeFor===r;return h`
      <div class="section-heading heading-row">
        <span>${f(this.hass,"section.memory")}</span>
        ${n?h`<button
                class="set-btn ${a?"active":""}"
                @click=${()=>this._toggleSaveMode(r)}
              >
                <ha-icon
                  icon=${a?"mdi:close":"mdi:content-save-edit-outline"}
                ></ha-icon>
                <span>${f(this.hass,a?"memory.cancel":"memory.set")}</span>
              </button>`:d}
      </div>
      ${a?h`<div class="hint">${f(this.hass,"memory.set_hint")}</div>`:d}
      <div class="tiles">${t.map(l=>this._memoryTile(l,a,e.stop))}</div>
    `}_memoryTile(e,t,i){let n=e.goto??e.save;if(t){let a=!!e.save;return h`
        <button
          class="tile ${a?"save-mode":"is-disabled"}"
          ?disabled=${!a}
          @click=${()=>a&&this._saveMemory(e)}
        >
          <ha-icon class="icon" icon="mdi:content-save"></ha-icon>
          <span class="tile-label">${S(this.hass,n)}</span>
        </button>
      `}let r=!!e.goto;return r?this._actionTile(e.goto,i):h`
      <button
        class="tile ${r?"":"is-disabled"}"
        ?disabled=${!r}
        @click=${()=>e.goto&&this._press(e.goto)}
      >
        ${this._icon(n)}
        <span class="tile-label">${S(this.hass,n)}</span>
      </button>
    `}_lighting(e){let t=e.lights,i=t.light??t.switch;if(!wt(e))return d;let n=i||t.state||t.level||t.numbers?.length||t.timer||t.toggle||t.cycle||t.timerMinutes||t.timerToggle||t.buttons?.length;return h`
      ${this._heading("section.lighting")}
      ${t.mood&&n?this._subheading("lighting.floor"):d}
      ${i?this._usesLightToggleFallback(e)?this._moreInfoRow(i):this._switchRow(i):d}
      ${t.switches?.map(r=>this._switchRow(r))}
      ${t.state?this._moreInfoRow(t.state):d}
      ${t.states?.map(r=>this._moreInfoRow(r))}
      ${t.level?this._moreInfoRow(t.level):d}
      ${t.numbers?.map(r=>this._moreInfoRow(r))}
      ${t.timer?this._moreInfoRow(t.timer):d}
      ${t.timerMinutes?this._moreInfoRow(t.timerMinutes):d}
      ${!t.timerAppliesImmediately&&(t.timerMinutes||t.timerToggle)?h`<div class="hint">${f(this.hass,"lighting.timer_pending")}</div>`:d}
      ${t.toggle||t.cycle||t.timerToggle||t.buttons?.length?h`<div class="tiles">
              ${t.toggle?this._tile(t.toggle,()=>this._press(t.toggle)):d}
              ${t.cycle?this._tile(t.cycle,()=>this._press(t.cycle)):d}
              ${t.timerToggle?this._tile(t.timerToggle,()=>this._press(t.timerToggle)):d}
              ${t.buttons?.map(r=>this._actionTile(r,e.stop))}
            </div>`:d}
      ${t.mood?h`
        ${this._subheading("lighting.mood")}
        ${t.mood.selects.map(r=>this._moreInfoRow(r))}
        ${t.mood.numbers.map(r=>this._moreInfoRow(r))}
        ${t.mood.toggle||t.mood.buttons?.length?h`<div class="tiles">
          ${t.mood.toggle?this._tile(t.mood.toggle,()=>this._press(t.mood.toggle)):d}
          ${t.mood.buttons?.map(r=>this._tile(r,()=>this._press(r)))}
        </div>`:d}
      `:d}
    `}_massage(e){let t=e.massage;return xt(e)?h`
      ${this._heading("section.massage")}
      ${t.buttons.length?h`<div class="tiles">
              ${t.buttons.map(i=>this._actionTile(i,e.stop))}
            </div>`:d}
      ${t.switches?.map(i=>this._switchRow(i))}
      ${t.numbers.map(i=>this._moreInfoRow(i))}
      ${t.selects?.map(i=>this._moreInfoRow(i))}
      ${t.states?.map(i=>this._moreInfoRow(i))}
      ${t.timer?this._moreInfoRow(t.timer):d}
    `:d}_climate(e){let t=Et(e);return t.length===0?d:h`
      ${this._heading("section.climate")}
      ${t.map(i=>this._moreInfoRow(i))}
    `}_connection(e){return!e.connect&&!e.disconnect?d:h`
      ${this._heading("section.connection")}
      <div class="tiles">
        ${e.connect?this._tile(e.connect,()=>this._press(e.connect),{icon:"mdi:bluetooth-connect",cls:"success"}):d}
        ${e.disconnect?this._tile(e.disconnect,()=>this._press(e.disconnect),{icon:"mdi:bluetooth-off"}):d}
      </div>
    `}_heading(e){return h`<div class="section-heading">${f(this.hass,e)}</div>`}_subheading(e){return h`<div class="lighting-heading">${f(this.hass,e)}</div>`}_tile(e,t,i={}){return h`
      <button class="tile ${i.cls??""}" @click=${t}>
        ${this._icon(e,i.icon)}
        <span class="tile-label">${S(this.hass,e)}</span>
      </button>
    `}_onRowKey(e,t){e.target===e.currentTarget&&(e.key==="Enter"||e.key===" ")&&(e.preventDefault(),t())}_toggleRow(e){let i=this._state(e)?.state==="on",n=S(this.hass,e);return h`
      <div class="entity-row" @click=${()=>this._moreInfo(e)}>
        <button class="entity-row-details" @click=${r=>{r.stopPropagation(),this._moreInfo(e)}}>
          ${this._icon(e)}
          <div class="entity-row-text">
            <span>${n}</span>
            <span class="secondary">${this._stateText(e)}</span>
          </div>
        </button>
        <button
          class="toggle ${i?"on":""}"
          role="switch"
          aria-label=${n}
          aria-checked=${i?"true":"false"}
          @click=${r=>{r.stopPropagation(),this._toggle(e)}}
        >
          <span class="knob"></span>
        </button>
      </div>
    `}_switchRow(e){let t=this._state(e);if(t?.attributes.assumed_state!==!0&&(t?.state==="on"||t?.state==="off"))return this._toggleRow(e);let i=e.split(".",1)[0],n=S(this.hass,e),r=this._t("action.off"),a=this._t("action.on");return h`
      <div class="entity-row" role="group" aria-label=${n}>
        <button class="entity-row-details" aria-label=${n} @click=${()=>this._moreInfo(e)}>
          ${this._icon(e)}
          <span class="entity-row-text">
            <span>${n}</span>
            <span class="secondary">${this._stateText(e)}</span>
          </span>
        </button>
        <button class="dialog-btn" aria-label=${`${n}: ${r}`}
          @click=${()=>this._call(i,"turn_off",e)}>${r}</button>
        <button class="dialog-btn" aria-label=${`${n}: ${a}`}
          @click=${()=>this._call(i,"turn_on",e)}>${a}</button>
      </div>
    `}_moreInfoRow(e){let t=S(this.hass,e);return h`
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
    `}_icon(e,t){let i=this._state(e);return i?h`<ha-state-icon
        class="icon"
        .hass=${this.hass}
        .stateObj=${i}
      ></ha-state-icon>`:h`<ha-icon class="icon" icon=${t??"mdi:bed"}></ha-icon>`}_notice(e){return h`<ha-card><div class="notice">${f(this.hass,e)}</div></ha-card>`}_estimateSideKey(e,t){let i=[e.estimateRemote,e.stop,...e.motors.flatMap(n=>[n.estimate,n.reference])];for(let n of i){let r=n?this._state(n)?.attributes.bed_side:void 0;if(r==="left"||r==="right")return r}return t===0?"left":"right"}_t(e,t){return f(this.hass,e,t)}_contextEstimates(e){return e.sides.flatMap(t=>le(this.hass,t.motors))}_estimatesByKey(e){return Object.fromEntries(e.sides.map(t=>[t.key,le(this.hass,t.motors)]))}_estimateService(e,t,i={}){return this.hass?.callService(z,e,{device_id:t.deviceId,...t.side?{side:t.side}:{},...i})??Promise.resolve()}_toast(e){this.dispatchEvent(new CustomEvent("hass-notification",{detail:{message:e},bubbles:!0,composed:!0}))}_positionHeading(e){let t=gt(e);return t?h`<div class="section-heading heading-row">
      <span>${this._t("section.position")}</span>
      <span class="estimate-chip chip-${t}">${this._t(`estimate.chip_${t}`)}</span>
    </div>`:this._heading("section.position")}_estimateValues(e){return e.map(t=>`${this._motorName({key:t.motor})} ${X({...t,state:t.percent===void 0?"unknown":"tracking"},(i,n)=>this._t(i,n))}`).join(", ")}_estimateAlertTemplate(e,t){let i=pi(t);if(!i)return d;let n,r,a=h`<button class="set-btn" @click=${()=>this._openReference(e)}>
      ${this._t("estimate.set_reference")}</button>`;if(i.kind==="calibrate")n=this._t("estimate.alert_calibrate"),r=h`<button class="set-btn" @click=${this._openSettings}>
        ${this._t("estimate.calibrate_now")}</button>`;else if(i.kind==="unconfirmed")n=this._t("estimate.alert_unconfirmed",{values:this._estimateValues(i.estimates)}),r=h`<button class="set-btn" @click=${()=>void this._estimateService("estimate_confirm_unchanged",e).catch(()=>{})}>
        ${this._t("estimate.unchanged")}</button>${a}`;else{let l=`estimate.reason_${i.reason??"not_referenced"}`,c=this._t(l);n=this._t("estimate.alert_unknown",{reason:c===l?this._t("estimate.reason_not_referenced"):c}),r=a}return h`<div class="estimate-alert alert-${i.kind}" role="status">
      <ha-icon icon=${i.kind==="calibrate"?"mdi:tune-variant":"mdi:alert-outline"}></ha-icon>
      <span class="estimate-alert-text">${n}</span>
      <div class="estimate-alert-actions">${r}</div>
    </div>`}_estimateOverview(e){let t=e.sides.flatMap(i=>{let n=le(this.hass,i.motors);return n.length?[{side:i,estimates:n}]:[]});return t.length===0?d:h`<div class="estimate-overview">
      ${t.map(({side:i,estimates:n})=>h`<div class="estimate-overview-row">
        <span class="estimate-overview-side">${i.label}</span>
        ${Ke(n)?h`<span>${n.map(r=>`${this._motorName({key:r.motor})} ${X(r,(a,l)=>this._t(a,l))}`).join(" \xB7 ")}</span>`:h`<span>${this._t("estimate.unknown")} ·
              <button class="link-btn" @click=${()=>this._openReference({deviceId:i.deviceId,paired:!0,sides:[i],savedPositions:e.savedPositions})}>${this._t("estimate.set_reference")}</button></span>`}
      </div>`)}
    </div>`}_savedPositions(e){if(!e.savedPositions)return d;let t=this._contextEstimates(e),i=_t(ft(this.hass,e.savedPositions),e.sides.map(c=>c.key));if(t.length===0&&i.length===0)return d;let n=this._estimatesByKey(e),r=this._savedEditFor===e.deviceId,a=Ke(t),l=e.sides.map(c=>n[c.key]??[]);return h`
      <div class="section-heading heading-row">
        <span>${this._t("section.saved_positions")}</span>
        ${i.length?h`<button class="set-btn ${r?"active":""}"
              @click=${()=>{this._savedEditFor=r?void 0:e.deviceId}}>
              <ha-icon icon=${r?"mdi:check":"mdi:pencil-outline"}></ha-icon>
              <span>${this._t(r?"estimate.done":"estimate.edit")}</span>
            </button>`:d}
      </div>
      ${r?h`<div class="hint">${this._t("estimate.edit_hint")}</div>`:d}
      <div class="tiles">
        ${i.map(c=>{let u=mi(c,n),p=e.paired?ui(c):"bed";return h`<button
            class="tile ${r?"save-mode":""} ${!r&&!u?"is-disabled":""}"
            ?disabled=${!r&&!u}
            @click=${()=>r?this._openEdit(e,c):this._recall(e,c)}>
            <ha-icon class="icon" icon=${r?"mdi:pencil-outline":"mdi:bookmark-outline"}></ha-icon>
            <span class="tile-label">${c.name}</span>
            ${p!=="bed"?h`<span class="tile-sublabel">${this._t(`estimate.scope_${p}`)}</span>`:d}
          </button>`})}
        ${r?d:(e.matchSides??[]).map(c=>this._matchTile(c,l))}
        <button class="tile ${a?"":"is-disabled"}" ?disabled=${!a}
          @click=${()=>{this._estimateDialog={kind:"save",ctx:e,name:"",button:!0}}}>
          <ha-icon class="icon" icon="mdi:bookmark-plus-outline"></ha-icon>
          <span class="tile-label">${this._t("estimate.save")}</span>
        </button>
      </div>
      <div class="hint estimate-footer">${this._t("estimate.footer")}</div>
    `}_matchTile(e,t){let i=gi(this._state(e)?.attributes.motors,t);return h`<button class="tile ${i?"":"is-disabled"}" ?disabled=${!i}
      @click=${()=>{this._hold.abandon(),this._call("button","press",e)}}>
      ${this._icon(e)}
      <span class="tile-label">${S(this.hass,e)}</span>
    </button>`}_recall(e,t){this._hold.abandon(),this._estimateService("estimate_recall_position",{...e,side:void 0},{position:t.id}).then(()=>this._toast(this._t("estimate.recalled",{name:t.name}))).catch(()=>{})}_openReference(e){this._estimateDialog={kind:"reference",ctx:e,choice:"flat",phase:"choose"}}_openEdit(e,t){this._estimateDialog={kind:"edit",ctx:e,position:t,name:t.name,button:t.button}}_stopEstimate(e){this._estimateService("stop_all",e).catch(()=>{})}updated(e){super.updated(e),this._detailsCard&&(this._detailsCard.hass=this.hass);let t=this.renderRoot?.querySelector?.("dialog.estimate-dialog");t&&!t.open&&t.showModal()}_estimateDialogTemplate(){let e=this._estimateDialog;if(!e)return d;let t=e.kind==="confirm"?this._confirmDialog(e.entityId):e.kind==="reference"?this._referenceDialog(e):e.kind==="save"?this._saveDialog(e):this._editDialog(e);return h`<dialog class="estimate-dialog" @close=${this._closeEstimateDialog}>
      ${t}
    </dialog>`}_confirmDialog(e){let t=S(this.hass,e),i=this.hass?.states[e]?.attributes.card_role==="save";return h`
      <p>${this._t(i?"action.confirm":"action.confirm_send",{action:t})}</p>
      <div class="dialog-actions">
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" @click=${()=>{this._closeEstimateDialog(),this._sendPress(e,!0)}}>${t}</button>
      </div>`}_dialogMotors(e){let t=this._contextEstimates(e).filter(i=>i.state!=="not_calibrated").map(i=>i.motor);return[...new Set(t)]}_referenceDialog(e){let t=this._dialogMotors(e.ctx),i=t.map(u=>this._motorName({key:u})).join(", "),n=[{value:"flat",title:this._t("estimate.ref_flat"),detail:this._t(t.length===1?"estimate.ref_flat_detail_one":"estimate.ref_flat_detail",{motors:i})},{value:"lower",title:this._t("estimate.ref_lower"),detail:this._t("estimate.ref_lower_detail")},...t.length>1?t.map(u=>({value:`only:${u}`,title:this._t("estimate.ref_only",{motor:this._motorName({key:u})}),detail:this._t("estimate.ref_only_detail")})):[]],r=e.choice==="lower"&&e.phase==="choose",a=e.choice.startsWith("only:")?[e.choice.slice(5)]:t,l=()=>{if(e.phase!=="lowering"){if(r){let u={...e,phase:"lowering"};this._estimateDialog=u,this._estimateService("lower_to_flat",e.ctx).then(()=>{this._estimateDialog===u&&(this._estimateDialog={...e,phase:"lowered"})},()=>{this._estimateDialog===u&&(this._estimateDialog={...e,phase:"choose"})});return}this._estimateService("estimate_set_reference",e.ctx,{motors:a}).catch(()=>{}),this._estimateDialog=void 0}},c=e.phase==="lowering"?"estimate.ref_lowering_running":e.phase==="lowered"?"estimate.ref_lowering":"estimate.ref_text";return h`
      <h2>${this._t("estimate.ref_title")}</h2>
      <p class="dialog-text">${this._t(c)}</p>
      ${e.phase!=="choose"?d:h`<div class="dialog-choices" role="radiogroup">
        ${n.map(u=>h`<label class="dialog-choice">
          <input type="radio" name="reference" .checked=${e.choice===u.value}
            @change=${()=>{this._estimateDialog={...e,choice:u.value}}} />
          <span><strong>${u.title}</strong><span class="dialog-detail">${u.detail}</span></span>
        </label>`)}
      </div>`}
      <div class="dialog-actions">
        ${e.phase==="lowering"?h`<button class="dialog-btn danger" @click=${()=>{this._stopEstimate(e.ctx),this._estimateDialog={...e,phase:"choose"}}}>${this._t("action.stop")}</button>`:d}
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" ?disabled=${e.phase==="lowering"} @click=${l}>
          ${this._t(r?"estimate.ref_lower_start":"estimate.ref_confirm")}</button>
      </div>`}_estimateList(e){return h`<div class="dialog-values">
      ${e.sides.flatMap(t=>le(this.hass,t.motors).map(i=>h`
        <div class="dialog-value"><span>${e.paired?`${t.label} `:""}${this._motorName({key:i.motor})}</span>
          <span>${X(i,(n,r)=>this._t(n,r))}</span></div>`))}
    </div>`}_saveDialog(e){let t=e.name.trim(),i=()=>{t&&(this._estimateService("estimate_save_position",e.ctx,{name:t,create_button:e.button}).catch(()=>{}),this._estimateDialog=void 0)};return h`
      <h2>${this._t("estimate.save_title")}</h2>
      <label class="dialog-field"><span>${this._t("estimate.name")}</span>
        <input type="text" maxlength="40" .value=${e.name}
          @input=${n=>{this._estimateDialog={...e,name:n.target.value}}} />
      </label>
      ${this._estimateList(e.ctx)}
      <label class="dialog-check">
        <input type="checkbox" .checked=${e.button}
          @change=${n=>{this._estimateDialog={...e,button:n.target.checked}}} />
        <span><strong>${this._t("estimate.create_button")}</strong>
          <span class="dialog-detail">${this._t("estimate.create_button_detail")}</span></span>
      </label>
      <p class="dialog-text">${this._t("estimate.save_note")}</p>
      <div class="dialog-actions">
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" ?disabled=${!t} @click=${i}>${this._t("estimate.save_confirm")}</button>
      </div>`}_editDialog(e){let{position:t,ctx:i}=e,n=this._estimatesByKey(i),a=Object.keys(t.beds).every(v=>Ke(n[v]??[])),l=e.name.trim(),c=(v,k={})=>{this._estimateService(v,{...i,side:void 0},{position:t.id,...k}).catch(()=>{}),this._estimateDialog=void 0},u=_t(ft(this.hass,i.savedPositions),i.sides.map(v=>v.key)),p=u.findIndex(v=>v.id===t.id),g=v=>{this._estimateService("estimate_move_position",{...i,side:void 0},{position:t.id,direction:v}).catch(()=>{})},b=v=>v==="bed"?"":`${this._t(`card.${v}_side`)} `;return h`
      <h2>${this._t("estimate.edit_title",{name:t.name})}</h2>
      <label class="dialog-field"><span>${this._t("estimate.name")}</span>
        <input type="text" maxlength="40" .value=${e.name}
          @input=${v=>{this._estimateDialog={...e,name:v.target.value}}} />
      </label>
      <div class="dialog-values">
        <div class="dialog-value dialog-value-head"><span></span>
          <span>${this._t("estimate.saved")}</span><span>${this._t("estimate.now")}</span></div>
        ${Object.entries(t.beds).flatMap(([v,k])=>Object.entries(k).map(([y,E])=>{let T=n[v]?.find(oe=>oe.motor===y);return h`<div class="dialog-value">
              <span>${b(v)}${this._motorName({key:y})}</span>
              <span>${Math.round(E)}%</span>
              <span>${T?X(T,(oe,Ye)=>this._t(oe,Ye)):"-"}</span>
            </div>`}))}
      </div>
      ${u.length>1?h`<div class="dialog-order">
        <button class="dialog-btn" ?disabled=${p<=0}
          @click=${()=>g("earlier")}>${this._t("estimate.move_earlier")}</button>
        <button class="dialog-btn" ?disabled=${p<0||p>=u.length-1}
          @click=${()=>g("later")}>${this._t("estimate.move_later")}</button>
      </div>`:d}
      <label class="dialog-check">
        <input type="checkbox" .checked=${e.button}
          @change=${v=>{this._estimateDialog={...e,button:v.target.checked}}} />
        <span><strong>${this._t("estimate.create_button")}</strong>
          <span class="dialog-detail">${this._t("estimate.create_button_detail")}</span></span>
      </label>
      ${a?d:h`<p class="dialog-text">${this._t("estimate.update_blocked")}</p>`}
      <div class="dialog-actions">
        <button class="dialog-btn danger" @click=${()=>c("estimate_delete_position")}>${this._t("estimate.delete")}</button>
        <button class="dialog-btn" ?disabled=${!a} @click=${()=>c("estimate_update_position")}>${this._t("estimate.update")}</button>
        <button class="dialog-btn primary" ?disabled=${!l}
          @click=${()=>c("estimate_rename_position",{name:l,create_button:e.button})}>${this._t("estimate.save_confirm")}</button>
      </div>`}_state(e){return this.hass?.states[e]}_title(e=this._config?.device_id){return this._config?.name?this._config.name:j(this.hass,e)??f(this.hass,"card.default_name")}_motorName(e){let t=`motor.${e.key}`,i=f(this.hass,t);if(i!==t)return i;let n=e.key.split("_").map(a=>a.charAt(0).toUpperCase()+a.slice(1)).join(" "),r=e.cover??e.nameFrom;return r?S(this.hass,r,n):n}_angle(e){let t=e.angle??e.position;if(!t)return;let i=Number.parseFloat(this._state(t)?.state??"");return Number.isFinite(i)?i:void 0}_readout(e){let t=e.angle??e.position;if(t){let n=this._angle(e);if(n===void 0)return;let r=this._state(t)?.attributes.unit_of_measurement,a=e.angle?"\xB0":"%";return`${Math.round(n)}${typeof r=="string"?r:a}`}let i=Ee(this.hass,e);if(i)return X(i,(n,r)=>f(this.hass,n,r));if(e.cover){let n=this._state(e.cover)?.attributes.current_position;return typeof n=="number"?`${Math.round(n)}%`:void 0}}_stateText(e){let t=this._state(e);if(!t)return"";let i=this.hass?.formatEntityState;return typeof i=="function"?i(t):t.state}_collectWatched(e){let t=new Set;for(let i of e.motors)[i.cover,i.up,i.down,i.angle,i.position,i.estimate,i.reference].forEach(n=>n&&t.add(n));[e.estimateRemote,e.savedPositions,...e.matchSides??[]].forEach(i=>i&&t.add(i)),[...e.presets,...e.presetSaves].forEach(i=>t.add(i));for(let i of e.memory)[i.goto,i.save].forEach(n=>n&&t.add(n));return[e.stop,e.synchro,e.controlSide,e.connect,e.disconnect,e.connectivity,e.lights.light,e.lights.switch,e.lights.state,...e.lights.states??[],e.lights.level,e.lights.toggle,e.lights.cycle,e.lights.timer,e.lights.timerMinutes,e.lights.timerToggle,e.lights.mood?.toggle,e.massage.timer].forEach(i=>i&&t.add(i)),e.firmness.forEach(i=>t.add(i)),[...e.extraStops??[],...e.motorExtras??[]].forEach(i=>t.add(i)),e.massage.buttons.forEach(i=>t.add(i)),e.lights.buttons?.forEach(i=>t.add(i)),e.lights.numbers?.forEach(i=>t.add(i)),e.massage.numbers.forEach(i=>t.add(i)),e.massage.selects?.forEach(i=>t.add(i)),e.massage.states?.forEach(i=>t.add(i)),e.massage.switches?.forEach(i=>t.add(i)),e.lights.switches?.forEach(i=>t.add(i)),e.lights.mood?.selects.forEach(i=>t.add(i)),e.lights.mood?.numbers.forEach(i=>t.add(i)),e.lights.mood?.buttons?.forEach(i=>t.add(i)),e.utility.forEach(i=>t.add(i)),e.utilityNumbers?.forEach(i=>t.add(i)),e.utilitySelects?.forEach(i=>t.add(i)),e.utilityStates?.forEach(i=>t.add(i)),e.utilitySwitches?.forEach(i=>t.add(i)),e.climate.entities.forEach(i=>t.add(i)),e.climate.selects.forEach(i=>t.add(i)),e.climate.numbers.forEach(i=>t.add(i)),[...t]}_startHold(e,t,i,n,r,a){let l=null;if(e instanceof KeyboardEvent){if(e.key!=="Enter"&&e.key!==" "||(e.preventDefault(),e.repeat))return}else{if(e.button!==0||!e.isPrimary)return;e.currentTarget.setPointerCapture?.(e.pointerId),e.preventDefault(),l=e.pointerId}if(this._hold.tapMoving){this._hold.endTap();return}!((t.heldControls?.[i]??t.heldControl)?.scopedRelease===!0)&&!L(t,i)&&this._markCompactTarget(t,n),this._hold.start(t,i,l,n,r??(n?[n]:[]),a,e instanceof KeyboardEvent?e.key:null,O(this.hass,n??t.holdEntityId??t.cover??t[i]))}_activateWithoutPointer(e,t,i,n,r){if(e.detail!==0)return;if(this._hold.tapMoving){this._hold.endTap();return}if(this._hold.heldKey!==null)return;(t.heldControls?.[i]??t.heldControl)?.scopedRelease===!0||this._markCompactTarget(t,n),this._hold.claimStopScope([...r??[],...n?[n]:[],...t.cover?[t.cover]:[]],O(this.hass,n??t.holdEntityId??t.cover??t[i])),Bt(this.hass,t,i)}_tapMove(e,t,i,n,r){!this._hold.tapMoving&&!L(e,t)&&this._markCompactTarget(e,i),this._hold.tap(e,t,i,n??(i?[i]:[]),r,O(this.hass,i??e.holdEntityId??e.cover??e[t]))}_retireCompactTargets(e,t){let i=e.cover??e.holdEntityId??e[t],n=O(this.hass,i);for(let[r,a]of[...this._compactStopTargets])if(!(r!==i&&!(n&&a.target&&he(n,a.target)))&&(this._compactStopTargets.delete(r),!a.pending&&a.target?.side==="both"&&n?.side!=="both"&&this.hass))for(let{bed:l}of I(this.hass,this._config?.device_id))for(let c of Ce(l)){let u=O(this.hass,c);n&&u&&!he(n,u)&&he(a.target,u)&&!this._compactStopTargets.has(c)&&this._retainCompactTarget(c)}}_markCompactTarget(e,t){this._config?.layout==="compact"&&(t?this._retainCompactTarget(t):e.cover&&this._retainCompactTarget(e.cover),this.requestUpdate())}_endPointerHold(e,t,i){this._hold.endFromPointer(t,e.pointerId,e.type!=="pointerup"||e.button===0,i,e.type==="pointercancel")}_endKeyHold(e,t,i){e.key!=="Enter"&&e.key!==" "||(e.stopPropagation(),this._hold.endKeyboard(t,i,e.key))}_endHold(e,t,i=!1){this._hold.end(e,t,i)}_motorStop(e,t,i){if(this._hold.tapMoving&&this._hold.tapDirection(e)===void 0&&this._hold.endTap(),e.cover){i?.length?pe(this._hold,e.cover,[...i,e.cover],e.coverStopScope==="side"?void 0:e.key,this.hass):(this._hold.stopCover(e,O(this.hass,e.cover),e.coverStopScope??"motor",t,Je(this.hass,e.cover)),this._cover(e.cover,"stop_cover"));return}pe(this._hold,t,i,void 0,this.hass)}_toggleSaveMode(e){this._saveModeFor=this._saveModeFor===e?void 0:e}_saveMemory(e){e.save&&this._press(e.save),this._saveModeFor=void 0}_call(e,t,i){this.hass?.callService(e,t,{entity_id:i})?.catch(()=>{})}_press(e){if(this.hass?.states[e]?.attributes.requires_confirmation===!0){this._estimateDialog={kind:"confirm",entityId:e};return}this._sendPress(e)}_sendPress(e,t=!1){this._hold.retireTap(),t?this.hass?.callService("adjustable_bed","press_confirmed",{entity_id:e,confirmed:!0})?.catch(()=>{}):this._call("button","press",e)}_cover(e,t){this._call("cover",t,e)}_toggle(e){this._call("homeassistant","toggle",e)}_setEntities(e,t){this.hass?.callService("homeassistant",t?"turn_on":"turn_off",{entity_id:e})?.catch(()=>{})}_moreInfo(e){this.dispatchEvent(new CustomEvent("hass-more-info",{detail:{entityId:e},bubbles:!0,composed:!0}))}};A.styles=fe`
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
  `,R([ce({attribute:!1})],A.prototype,"hass",2),R([P()],A.prototype,"_config",2),R([P()],A.prototype,"_saveModeFor",2),R([P()],A.prototype,"_activePairedPane",2),R([P()],A.prototype,"_synchronizingTo",2),R([P()],A.prototype,"_synchronizationFailed",2),R([P()],A.prototype,"_estimateDialog",2),R([P()],A.prototype,"_savedEditFor",2),R([P()],A.prototype,"_tapRevision",2),R([P()],A.prototype,"_detailsOpen",2);je("adjustable-bed-card",A);console.info(`%c adjustable-bed-card %c ${Ti} `,"color:white;background:#3f51b5;border-radius:3px 0 0 3px;padding:2px","color:#3f51b5;background:#e8eaf6;border-radius:0 3px 3px 0;padding:2px");export{A as AdjustableBedCard};
