// Reachy Supervisor dashboard. Vue is loaded as a global script, so there is no build step.
import { createMap } from './map.js';

const { createApp, reactive, ref, computed, watch, onMounted, onBeforeUnmount } = Vue;

const TOKEN_KEY = 'reachySupervisorToken';
const store = reactive({
  data: null,
  error: '',
  token: localStorage.getItem(TOKEN_KEY) || '',
  route: location.hash || '#/',
});

async function api(path, body) {
  const headers = {};
  if (store.token) headers['X-Supervisor-Token'] = store.token;
  if (body) headers['Content-Type'] = 'application/json';
  const response = await fetch('api/' + path, {
    method: body ? 'POST' : 'GET',
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || data.message || 'The app did not answer (' + response.status + ').');
  return data;
}

async function refresh() {
  try {
    store.data = await api('state');
    store.error = '';
  } catch (error) {
    store.error = error.message || 'The app did not answer.';
  }
}

const STATE_LABELS = { working: 'Working', needs_you: 'Needs you', idle: 'Idle', ended: 'Ended' };
const stateLabel = (state) => STATE_LABELS[state] || state;
const clock = (seconds) =>
  seconds ? new Date(seconds * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';

function ago(seconds, now) {
  if (!seconds) return 'no events yet';
  const delta = Math.max(0, (now || Date.now() / 1000) - seconds);
  if (delta < 90) return 'a moment ago';
  if (delta < 5400) return Math.round(delta / 60) + ' minutes ago';
  if (delta < 129600) return Math.round(delta / 3600) + ' hours ago';
  return Math.round(delta / 86400) + ' days ago';
}

function plain(text) {
  return (text || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[*_`>#|]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function firstSentence(text) {
  const clean = plain(text);
  if (!clean) return '';
  const match = clean.match(/^.*?[.!?](?=\s+[A-Z0-9"'(]|$)/);
  const sentence = match ? match[0] : clean;
  return sentence.length > 160 ? sentence.slice(0, 159).trimEnd() + '…' : sentence;
}

function shortReport(session) {
  if (session.state === 'needs_you') return 'Waits for you: ' + (session.detail || 'a permission or an answer') ;
  return firstSentence(session.last_message) || 'No report yet.';
}

const startedBy = (session) => (session.started_by_reachy ? 'Reachy' : 'You');

const StateBadge = {
  props: ['state'],
  setup: () => ({ stateLabel }),
  template: `<span class="state" :class="'s-' + state"><span class="dot" aria-hidden="true"></span>{{ stateLabel(state) }}</span>`,
};

const Overview = {
  components: { StateBadge },
  setup() {
    const view = ref(null);
    const labels = ref(null);
    const task = reactive({ project: '', text: '', mode: 'single', busy: false, message: '', ok: true });
    let map = null;

    const sessions = computed(() => (store.data ? store.data.sessions : []));
    const machines = computed(() => (store.data ? store.data.machines : []));
    const needs = computed(() => sessions.value.filter((s) => s.state === 'needs_you'));
    const live = computed(() => sessions.value.filter((s) => s.state !== 'ended'));
    const open = (id) => { location.hash = '#/session/' + id; };

    function draw() {
      if (map && store.data) map.update(machines.value, sessions.value);
    }
    onMounted(() => {
      map = createMap(view.value, labels.value, open);
      draw();
    });
    onBeforeUnmount(() => { if (map) map.dispose(); });
    watch(() => store.data, draw);
    watch(
      () => store.data && store.data.projects,
      (projects) => { if (!task.project && projects && projects.length) task.project = projects[0]; },
      { immediate: true },
    );

    async function start() {
      if (!task.text.trim() || !task.project) return;
      task.busy = true;
      task.message = '';
      try {
        const result = await api('task', { task: task.text, project: task.project, mode: task.mode });
        task.ok = result.ok;
        task.message = (result.ok ? task.project + ': ' : '') + result.message;
        if (result.ok) task.text = '';
      } catch (error) {
        task.ok = false;
        task.message = error.message;
      }
      task.busy = false;
      refresh();
    }

    return {
      store, view, labels, task, sessions, machines, needs, live, open, start,
      zoom: (factor) => map && map.zoom(factor), fit: () => map && map.fit(),
      clock, shortReport, startedBy,
    };
  },
  template: `
  <div class="head">
    <h1>Overview</h1>
    <div class="counters" v-if="store.data">
      <span><b>{{ machines.length }}</b> {{ machines.length === 1 ? 'machine' : 'machines' }}</span>
      <span><b>{{ live.length }}</b> live {{ live.length === 1 ? 'session' : 'sessions' }}</span>
      <span :class="{ warn: needs.length }"><b>{{ needs.length }}</b> {{ needs.length === 1 ? 'needs' : 'need' }} you</span>
    </div>
  </div>

  <form class="panel" @submit.prevent="start">
    <div class="task-form">
      <label class="sr" for="project">Project</label>
      <select id="project" v-model="task.project">
        <option v-for="p in (store.data ? store.data.projects : [])" :key="p">{{ p }}</option>
      </select>
      <label class="sr" for="task">Task for Claude Code</label>
      <input id="task" v-model="task.text" placeholder="Describe the task, or say it to Reachy" autocomplete="off">
      <label class="sr" for="mode">Mode</label>
      <select id="mode" v-model="task.mode">
        <option value="single">One agent</option>
        <option value="swarm">Swarm: orchestrator, 5 implementors, reviewer</option>
        <option value="plan">Plan only: waves and rows</option>
      </select>
      <button class="btn primary" type="submit" :disabled="task.busy || !task.text.trim() || !task.project">Make it so</button>
    </div>
    <div class="result" :class="{ bad: !task.ok }" role="status" v-if="task.message">{{ task.message }}</div>
    <div class="hint">The task starts on this machine, in a folder that Claude Code trusts. By voice, Reachy reads the task back first, unless you say "make it so".</div>
  </form>

  <div class="row">
    <section class="map col-2" aria-label="Live map">
      <div class="map-view">
        <div ref="view" style="position:absolute;inset:0"></div>
        <div class="map-labels" ref="labels" aria-hidden="true"></div>
        <div class="map-hint">Drag to rotate. Scroll to zoom. Select a session to open it.</div>
        <div class="map-tools">
          <button class="btn" type="button" aria-label="Zoom in" @click="zoom(0.8)">+</button>
          <button class="btn" type="button" aria-label="Zoom out" @click="zoom(1.25)">&minus;</button>
          <button class="btn" type="button" aria-label="Reset the view" @click="fit()">Fit</button>
        </div>
      </div>
      <div class="legend">
        <span><svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14"><polygon points="13,7 10,2 4,2 1,7 4,12 10,12" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>Started by Reachy</span>
        <span><svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14"><circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>Started by you</span>
        <span class="s-working"><span class="dot"></span>Working</span>
        <span class="s-needs_you"><span class="dot"></span>Needs you</span>
        <span class="s-idle"><span class="dot"></span>Idle, turn complete</span>
        <span class="s-ended"><span class="dot"></span>Ended</span>
      </div>
    </section>

    <div class="col-1">
      <section class="panel">
        <h2 class="s-needs_you">Needs you</h2>
        <div class="empty" v-if="!needs.length">No session waits for you.</div>
        <div class="need" v-for="s in needs" :key="s.session_id">
          <div class="need-top"><strong>{{ s.project }}</strong><span class="mono hint">{{ s.machine }}</span></div>
          <div>{{ s.detail || 'The session waits for a permission or an answer.' }}</div>
          <div class="hint">Open the session to answer. Reachy cannot answer a permission prompt.</div>
          <div><a class="btn warm" :href="'#/session/' + s.session_id">Details</a></div>
        </div>
      </section>
      <section class="panel">
        <div class="panel-head"><h2>Status feed</h2><span class="hint">What Reachy said{{ store.data && store.data.settings.telegram ? ', also sent to Telegram' : '' }}</span></div>
        <div class="empty" v-if="!store.data || !store.data.feed.length">Nothing yet.</div>
        <div class="feed-line" v-for="(f, i) in (store.data ? store.data.feed.slice(0, 8) : [])" :key="i">
          <time>{{ clock(f.t) }}</time><span>{{ f.text }}</span>
        </div>
      </section>
    </div>
  </div>

  <section class="panel flush" aria-label="Sessions">
    <div class="table-wrap">
      <table>
        <thead><tr><th scope="col">Project</th><th scope="col">Task</th><th scope="col">Machine</th><th scope="col">Started by</th><th scope="col">State</th><th scope="col">Last report</th></tr></thead>
        <tbody>
          <tr v-if="!sessions.length"><td colspan="6">No sessions yet. Start a Claude Code session, or give Reachy a task.</td></tr>
          <tr class="clickable" v-for="s in sessions" :key="s.session_id" @click="open(s.session_id)">
            <td class="strong"><a :href="'#/session/' + s.session_id" @click.stop>{{ s.project }}</a></td>
            <td>{{ s.task || 'No task text.' }}</td>
            <td class="mono">{{ s.machine }}</td>
            <td>{{ startedBy(s) }}</td>
            <td><state-badge :state="s.state"></state-badge></td>
            <td>{{ shortReport(s) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>`,
};

const SessionDetail = {
  components: { StateBadge },
  props: ['id'],
  setup(props) {
    const session = computed(() => (store.data ? store.data.sessions.find((s) => s.session_id === props.id) : null));
    const canContinue = computed(() => {
      const s = session.value;
      return !!s && s.started_by_reachy && s.is_local && (s.state === 'idle' || s.state === 'ended');
    });
    const canNote = computed(() => {
      const s = session.value;
      if (!s || s.state === 'ended') return false;
      const machine = store.data.machines.find((m) => m.name === s.machine);
      return s.is_local || !!(machine && machine.relay);
    });
    const form = reactive({ how: 'note', text: '', busy: false, message: '', ok: true });
    watch(canContinue, (yes) => { form.how = yes ? 'continue' : 'note'; }, { immediate: true });
    const events = computed(() => (session.value ? session.value.events.slice().reverse() : []));

    async function send() {
      if (!form.text.trim()) return;
      form.busy = true;
      form.message = '';
      try {
        const result = await api('message', { session_id: props.id, message: form.text, how: form.how });
        form.ok = result.ok;
        form.message = result.message;
        if (result.ok) form.text = '';
      } catch (error) {
        form.ok = false;
        form.message = error.message;
      }
      form.busy = false;
      refresh();
    }
    return { store, session, canContinue, canNote, form, events, send, clock, startedBy };
  },
  template: `
  <div v-if="!session" class="panel">
    <h1>Session</h1>
    <div class="empty">{{ store.data ? 'This session is not known any more.' : 'Loading.' }}</div>
    <div><a class="btn" href="#/">Back to the overview</a></div>
  </div>
  <template v-else>
    <div class="head">
      <div>
        <div class="hint"><a href="#/">Overview</a> / {{ session.machine }} / {{ session.project }}</div>
        <h1>{{ session.project }}</h1>
      </div>
      <state-badge :state="session.state"></state-badge>
      <span class="chip">Started by {{ startedBy(session) }}</span>
      <span class="chip mono">{{ session.session_id.slice(0, 8) }}</span>
    </div>

    <div class="row">
      <div class="col-2">
        <section class="panel">
          <h2>Task</h2>
          <div style="font-size:16px">{{ session.task || 'No task text. The session got no prompt after the hooks were added.' }}</div>
          <div class="hint mono">{{ session.cwd }}</div>
        </section>
        <section class="panel" v-if="session.state === 'needs_you'">
          <h2 class="s-needs_you">Waits for you</h2>
          <div>{{ session.detail || 'The session waits for a permission or an answer.' }}</div>
          <div class="hint">Open the session to answer. On this machine: <span class="mono">claude attach {{ session.session_id.slice(0, 8) }}</span> for a background session, or go to its terminal.</div>
        </section>
        <section class="panel">
          <div class="panel-head"><h2>Last report</h2><span class="hint">The final message of the last turn</span></div>
          <div class="report" v-if="session.last_message">{{ session.last_message }}</div>
          <div class="empty" v-else>No report yet. A report arrives when a turn ends.</div>
        </section>
        <section class="panel">
          <div class="panel-head"><h2>Events</h2><span class="hint">Newest first, the last {{ events.length }}</span></div>
          <div class="empty" v-if="!events.length">No events are recorded for this session.</div>
          <div class="event" v-for="(e, i) in events" :key="i">
            <time>{{ clock(e.t) }}</time><span class="name">{{ e.name }}</span><span class="text">{{ e.text }}</span>
          </div>
        </section>
      </div>

      <div class="col-1">
        <form class="panel" @submit.prevent="send">
          <h2>Send a message</h2>
          <fieldset style="border:0;padding:0;margin:0">
            <legend class="hint" style="padding:0">How the session gets it</legend>
            <label class="choice"><input type="radio" value="continue" v-model="form.how" :disabled="!canContinue"><span><strong>Continue the session</strong><small>For a session that Reachy started on this machine, when it does not work. It takes your message as its next task.</small></span></label>
            <label class="choice"><input type="radio" value="note" v-model="form.how" :disabled="!canNote"><span><strong>Send a note</strong><small>For a live session that you run. It reads the note as a message relayed by Reachy, not as text that you typed.</small></span></label>
          </fieldset>
          <label for="message">Message</label>
          <textarea id="message" rows="3" v-model="form.text" placeholder="Also update the changelog."></textarea>
          <button class="btn primary" type="submit" :disabled="form.busy || !form.text.trim() || (form.how === 'continue' ? !canContinue : !canNote)">{{ form.busy ? 'Sending' : 'Send' }}</button>
          <div class="result" :class="{ bad: !form.ok }" role="status" v-if="form.message">{{ form.message }}</div>
          <div class="hint" v-if="!canContinue && !canNote">Reachy cannot reach this session. It has ended, or its machine has no relay.</div>
          <div class="hint" v-else>A note takes about 10 seconds and uses a little of your Claude plan.</div>
        </form>
        <section class="panel">
          <h2>From Telegram</h2>
          <div class="hint" v-if="!store.data.settings.telegram">Telegram is not set up. Add the bot token and chat id to the .env file.</div>
          <div class="mono">status</div>
          <div class="mono">details {{ session.project }}</div>
          <div class="mono">{{ session.project }}: your message</div>
        </section>
      </div>
    </div>
  </template>`,
};

const Settings = {
  setup() {
    const setup = ref(null);
    const machineName = ref('laptop');
    const relay = ref(true);
    const copied = ref(false);
    const tokenInput = ref(store.token);

    onMounted(async () => {
      try { setup.value = await api('setup'); } catch (error) { setup.value = null; }
    });
    const command = computed(() => {
      const s = setup.value;
      if (!s) return '';
      const token = s.token || '<your token>';
      const name = (machineName.value || 'laptop').replace(/[^A-Za-z0-9._-]/g, '-');
      return 'python install_hooks.py --host ' + s.host + (s.port !== 7860 ? ' --port ' + s.port : '') +
        ' --machine ' + name + ' --token ' + token + (relay.value ? ' --relay' : '');
    });
    async function copy() {
      try {
        await navigator.clipboard.writeText(command.value);
        copied.value = true;
        setTimeout(() => { copied.value = false; }, 2000);
      } catch (error) { copied.value = false; }
    }
    function saveToken() {
      store.token = tokenInput.value.trim();
      if (store.token) localStorage.setItem(TOKEN_KEY, store.token); else localStorage.removeItem(TOKEN_KEY);
      refresh();
    }
    const now = computed(() => (store.data ? store.data.now : 0));

    // The editable app settings. Only a browser on the app's machine can save them.
    const config = ref(null);
    const form = reactive({
      speak: true, min_turn_seconds: 120, projects_root: '', permission_mode: 'auto',
      orchestrator_model: '', messenger_model: 'haiku', telegram_token: '', telegram_chat_id: '', hook_token: '',
    });
    const saving = reactive({ busy: false, message: '', ok: true });
    function fill(next) {
      config.value = next;
      const s = next.settings;
      Object.assign(form, {
        speak: s.speak, min_turn_seconds: s.min_turn_seconds, projects_root: s.projects_root,
        permission_mode: s.permission_mode, orchestrator_model: s.orchestrator_model,
        messenger_model: s.messenger_model, telegram_token: '', telegram_chat_id: s.telegram_chat_id,
        hook_token: s.hook_token,
      });
    }
    async function loadConfig() {
      try { fill(await api('config')); } catch (error) { config.value = null; }
    }
    onMounted(loadConfig);
    async function post(changes, done) {
      saving.busy = true;
      saving.message = '';
      try {
        const result = await api('config/settings', changes);
        saving.ok = result.ok;
        saving.message = result.ok ? done : result.message;
        if (result.ok) {
          fill(result.config);
          try { setup.value = await api('setup'); } catch (error) { /* keep the old command */ }
        }
      } catch (error) {
        saving.ok = false;
        saving.message = error.message;
      }
      saving.busy = false;
      refresh();
    }
    function saveSettings() {
      const s = config.value.settings;
      const changes = {};
      for (const key of ['speak', 'min_turn_seconds', 'projects_root', 'permission_mode', 'orchestrator_model', 'messenger_model', 'telegram_chat_id', 'hook_token']) {
        if (String(form[key]) !== String(s[key])) changes[key] = form[key];
      }
      if (form.telegram_token.trim()) changes.telegram_token = form.telegram_token.trim();
      if (!Object.keys(changes).length) { saving.ok = true; saving.message = 'Nothing changed.'; return; }
      post(changes, 'Saved. The app uses the new settings now.');
    }
    const newToken = () => post({ hook_token: 'generate' }, 'A new token is set. Run the install command again on each other machine.');

    return {
      store, setup, machineName, relay, copied, command, copy, tokenInput, saveToken, ago, now,
      config, form, saving, saveSettings, newToken,
    };
  },
  template: `
  <div class="head"><h1>Settings and machines</h1></div>

  <div class="grid">
    <section class="panel wide">
      <div class="panel-head"><h2>Machines</h2><span class="hint">Each machine sends Claude Code hook events to this app. A relay lets Reachy send notes to that machine.</span></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th scope="col">Machine</th><th scope="col">Last hook event</th><th scope="col">Relay</th><th scope="col">Reachy can</th></tr></thead>
          <tbody>
            <tr v-for="m in (store.data ? store.data.machines : [])" :key="m.name">
              <td class="strong mono">{{ m.name }}{{ m.is_local ? ' (this machine)' : '' }}</td>
              <td>{{ ago(m.last_event_at, now) }}</td>
              <td><span class="state" :class="m.relay ? 's-idle' : 's-ended'"><span class="dot"></span>{{ m.is_local ? 'Not needed' : m.relay ? 'Running' : 'Off' }}</span></td>
              <td>{{ m.can.join(', ') }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel wide" v-if="setup">
      <h2>Add a machine</h2>
      <div class="banner" v-if="!setup.token_set">No token is set. Set SUPERVISOR_HOOK_TOKEN in the .env file and restart the app. Other machines need the token.</div>
      <div class="row" style="align-items:flex-end">
        <div style="display:flex;flex-direction:column;gap:6px"><label for="mname">Name for the machine</label><input id="mname" v-model="machineName"></div>
        <label class="choice" style="padding-bottom:10px"><input type="checkbox" v-model="relay"><span>Also run the relay, so Reachy can send notes there</span></label>
      </div>
      <div>1. Copy <span class="mono">hooks/install_hooks.py</span> to the machine. It needs only Python.</div>
      <div>2. Run this command on the machine:</div>
      <div class="code-row">
        <code class="block">{{ command }}</code>
        <button class="btn" type="button" @click="copy">{{ copied ? 'Copied' : 'Copy' }}</button>
      </div>
      <div class="hint" v-if="!setup.token">The token is shown only in a browser on the machine that runs the app.</div>
      <div class="hint">3. The firewall of this machine must allow TCP port {{ setup.port }} from your local network. To undo the install, run <span class="mono">python install_hooks.py --remove</span> on that machine.</div>
    </section>

    <section class="panel">
      <h2>This browser</h2>
      <div class="hint">A browser on another device needs the token to use the dashboard. A browser on the app's own machine does not.</div>
      <label for="token">Token</label>
      <input id="token" type="password" v-model="tokenInput" autocomplete="off">
      <div><button class="btn" type="button" @click="saveToken">Save in this browser</button></div>
    </section>

    <form class="panel wide" v-if="config && config.editable" @submit.prevent="saveSettings">
      <div class="panel-head"><h2>App settings</h2><span class="hint">Saved to the .env file in the app's data folder. The app uses a change at once.</span></div>
      <div class="fields">
        <label class="choice field-wide"><input type="checkbox" v-model="form.speak"><span>Say alerts aloud<small>When this is off, alerts go to the status feed and to Telegram only.</small></span></label>
        <div class="field"><label for="minturn">Announce a completed turn after (seconds)</label><input id="minturn" type="number" min="0" max="86400" step="1" v-model="form.min_turn_seconds"><small class="hint">A session that Reachy started is always announced.</small></div>
        <div class="field"><label for="root">Folder that holds your projects</label><input id="root" class="mono" v-model="form.projects_root" autocomplete="off"><small class="hint">"Start a task in shop-api" runs in a folder of this folder.</small></div>
        <div class="field"><label for="perm">Permission mode for tasks that Reachy starts</label>
          <select id="perm" v-model="form.permission_mode"><option v-for="m in config.permission_modes" :key="m">{{ m }}</option></select>
          <small class="hint" v-if="form.permission_mode === 'bypassPermissions'" style="color:var(--orange)">bypassPermissions skips all permission checks. Use it only in folders you trust fully.</small>
        </div>
        <div class="field"><label for="orch">Orchestrator model</label><input id="orch" class="mono" v-model="form.orchestrator_model" placeholder="your default" autocomplete="off"><small class="hint">The model of the session that Reachy starts. Empty uses your Claude Code default.</small></div>
        <div class="field"><label for="helper">Model that delivers notes</label><input id="helper" class="mono" v-model="form.messenger_model" autocomplete="off"></div>
        <div class="field"><label for="bot">Telegram bot token</label><input id="bot" type="password" v-model="form.telegram_token" autocomplete="off" :placeholder="config.settings.telegram_token_set ? 'A token is set. Leave this empty to keep it.' : 'From @BotFather'"></div>
        <div class="field"><label for="chat">Telegram chat id</label><input id="chat" class="mono" v-model="form.telegram_chat_id" autocomplete="off"><small class="hint">Empty turns Telegram off.</small></div>
        <div class="field field-wide"><label for="hooktoken">Token for other machines and other browsers</label>
          <div class="code-row"><input id="hooktoken" class="mono" style="flex:1 1 320px;min-width:0" v-model="form.hook_token" autocomplete="off">
          <button class="btn" type="button" :disabled="saving.busy" @click="newToken">Make a new token</button></div>
          <small class="hint">After a change, each other machine needs the new token. Run the install command there again.</small>
        </div>
      </div>
      <div class="code-row" style="align-items:center">
        <button class="btn primary" type="submit" :disabled="saving.busy">{{ saving.busy ? 'Saving' : 'Save settings' }}</button>
        <span class="result" :class="{ bad: !saving.ok }" role="status" v-if="saving.message">{{ saving.message }}</span>
      </div>
      <div><a class="btn" href="/">Voice, personality and robot settings</a></div>
    </form>

    <section class="panel" v-else-if="store.data">
      <h2>App settings</h2>
      <div class="banner">You can change the settings only in a browser on the machine that runs the app.</div>
      <dl class="kv">
        <dt>Say alerts aloud</dt><dd>{{ store.data.settings.speak ? 'On' : 'Off' }}</dd>
        <dt>Telegram</dt><dd>{{ store.data.settings.telegram ? 'Connected' : 'Not set up' }}</dd>
        <dt>Announce a completed turn after</dt><dd>{{ store.data.settings.min_turn_seconds }} seconds</dd>
        <dt>Projects folder</dt><dd class="mono">{{ store.data.settings.projects_root }}</dd>
        <dt>Permission mode</dt><dd class="mono">{{ store.data.settings.permission_mode }}</dd>
        <dt>Orchestrator model</dt><dd class="mono">{{ store.data.settings.orchestrator_model }}</dd>
        <dt>Model that delivers notes</dt><dd class="mono">{{ store.data.settings.messenger_model }}</dd>
        <dt>Token for other machines</dt><dd>{{ store.data.settings.token_set ? 'Set' : 'Not set' }}</dd>
      </dl>
    </section>
  </div>`,
};

const MODE_NAMES = { single: 'One agent', swarm: 'Swarm', plan: 'Plan only' };

const Persona = {
  setup() {
    const config = ref(null);
    const persona = reactive({ prompt: '', tools: [], busy: false, message: '', ok: true, changed: false });
    const prompts = reactive({ mode: 'swarm', text: '', busy: false, message: '', ok: true });
    const restarting = ref('');

    function fill(next) {
      config.value = next;
      persona.prompt = next.persona.prompt;
      persona.tools = next.persona.tools.filter((t) => t.on).map((t) => t.name);
      prompts.text = next.prompts[prompts.mode].text;
    }
    onMounted(async () => {
      try { fill(await api('config')); } catch (error) { config.value = null; }
    });
    const editable = computed(() => !!(config.value && config.value.editable));
    function pick(mode) {
      prompts.mode = mode;
      prompts.text = config.value.prompts[mode].text;
      prompts.message = '';
    }
    async function send(target, path, body, done) {
      target.busy = true;
      target.message = '';
      try {
        const result = await api(path, body);
        target.ok = result.ok;
        target.message = result.ok ? done : result.message;
        if (result.ok) fill(result.config);
      } catch (error) {
        target.ok = false;
        target.message = error.message;
      }
      target.busy = false;
      return target.ok;
    }
    async function savePersona() {
      if (await send(persona, 'config/persona', { prompt: persona.prompt, tools: persona.tools }, 'Saved. Restart the app to use it.')) persona.changed = true;
    }
    async function restorePersona() {
      if (await send(persona, 'config/persona', { restore: true }, 'The default persona is back. Restart the app to use it.')) persona.changed = true;
    }
    const savePrompt = () => send(prompts, 'config/prompt', { mode: prompts.mode, text: prompts.text }, 'Saved. The next task uses it.');
    const restorePrompt = () => send(prompts, 'config/prompt', { mode: prompts.mode, restore: true }, 'The default prompt is back.');
    async function restart() {
      try {
        const result = await api('restart', {});
        restarting.value = result.message;
        persona.changed = false;
      } catch (error) { restarting.value = error.message; }
    }
    return { config, persona, prompts, editable, pick, savePersona, restorePersona, savePrompt, restorePrompt, restart, restarting, MODE_NAMES };
  },
  template: `
  <div class="head"><h1>Persona and prompts</h1></div>
  <div class="panel" v-if="!config"><div class="empty">Loading.</div></div>
  <template v-else>
    <div class="banner" v-if="!editable">You can change the persona and the prompts only in a browser on the machine that runs the app.</div>
    <div class="row">
      <form class="panel col-2" @submit.prevent="savePersona">
        <div class="panel-head"><h2>Persona</h2><span class="chip">{{ config.persona.is_default ? 'Default' : 'Changed by you' }}</span></div>
        <label for="persona">System prompt for Reachy's voice</label>
        <textarea id="persona" class="mono" rows="22" v-model="persona.prompt" :disabled="!editable" spellcheck="false"></textarea>
        <div class="hint">This text tells the voice model how to speak and when to use each tool. The voice session reads it when the app starts.</div>
        <div class="code-row" style="align-items:center">
          <button class="btn primary" type="submit" :disabled="!editable || persona.busy">Save persona</button>
          <button class="btn" type="button" :disabled="!editable || persona.busy || config.persona.is_default" @click="restorePersona">Restore the default</button>
          <button class="btn warm" type="button" v-if="persona.changed" @click="restart">Restart the app</button>
        </div>
        <div class="result" :class="{ bad: !persona.ok }" role="status" v-if="persona.message">{{ persona.message }}</div>
        <div class="result" role="status" v-if="restarting">{{ restarting }}</div>
      </form>
      <section class="panel col-1">
        <h2>Voice tools</h2>
        <div class="hint">What Reachy can do in a conversation. Save the persona to keep a change.</div>
        <label class="choice tool" v-for="t in config.persona.tools" :key="t.name">
          <input type="checkbox" :value="t.name" v-model="persona.tools" :disabled="!editable">
          <span><span class="mono">{{ t.name }}</span><small :style="t.name === 'go_to_sleep' ? 'color:var(--orange)' : ''">{{ t.what }}</small></span>
        </label>
      </section>
    </div>

    <form class="panel" @submit.prevent="savePrompt">
      <div class="panel-head"><h2>Task prompts</h2><span class="chip">{{ config.prompts[prompts.mode].is_default ? 'Default' : 'Changed by you' }}</span></div>
      <div class="hint">The text that Claude Code gets when Reachy starts a task. Reachy puts the spoken task where {task} is.</div>
      <div class="code-row" role="tablist" aria-label="Mode">
        <button v-for="(label, mode) in MODE_NAMES" :key="mode" type="button" role="tab" class="btn" :class="{ tab: prompts.mode === mode }" :aria-selected="prompts.mode === mode" @click="pick(mode)">{{ label }}</button>
      </div>
      <label for="prompt">Prompt for the mode "{{ MODE_NAMES[prompts.mode] }}"</label>
      <textarea id="prompt" class="mono" rows="14" v-model="prompts.text" :disabled="!editable" spellcheck="false"></textarea>
      <div class="code-row" style="align-items:center">
        <button class="btn primary" type="submit" :disabled="!editable || prompts.busy">Save prompt</button>
        <button class="btn" type="button" :disabled="!editable || prompts.busy || config.prompts[prompts.mode].is_default" @click="restorePrompt">Restore the default</button>
        <span class="result" :class="{ bad: !prompts.ok }" role="status" v-if="prompts.message">{{ prompts.message }}</span>
      </div>
    </form>
  </template>`,
};

const App = {
  components: { Overview, SessionDetail, Settings, Persona },
  setup() {
    const page = computed(() => {
      const route = store.route;
      if (route.startsWith('#/session/')) return { name: 'session', id: decodeURIComponent(route.slice(10)) };
      if (route.startsWith('#/settings')) return { name: 'settings' };
      if (route.startsWith('#/persona')) return { name: 'persona' };
      return { name: 'overview' };
    });
    let timer = 0;
    onMounted(() => {
      window.addEventListener('hashchange', () => { store.route = location.hash || '#/'; });
      refresh();
      timer = setInterval(() => { if (!document.hidden) refresh(); }, 2000);
    });
    onBeforeUnmount(() => clearInterval(timer));
    return { store, page };
  },
  template: `
  <div class="shell">
    <nav class="nav" aria-label="Main">
      <div class="brand">
        <svg aria-hidden="true" width="26" height="26" viewBox="0 0 26 26" fill="none" stroke="#5AA9FF" stroke-width="1.8" stroke-linecap="round"><rect x="5" y="9" width="16" height="12" rx="4"/><path d="M9 9 6 3M17 9l3-6"/><circle cx="10.5" cy="15" r="1.4"/><circle cx="15.5" cy="15" r="1.4"/></svg>
        <span>Reachy Supervisor</span>
      </div>
      <div class="nav-links">
        <a href="#/" :aria-current="page.name === 'overview' || page.name === 'session' ? 'page' : null">Overview</a>
        <a href="#/settings" :aria-current="page.name === 'settings' ? 'page' : null">Settings and machines</a>
        <a href="#/persona" :aria-current="page.name === 'persona' ? 'page' : null">Persona and prompts</a>
        <a href="/">Reachy voice page</a>
      </div>
      <div class="nav-card" v-if="store.data">
        <strong>{{ store.data.summary }}</strong>
        <span>Alerts aloud: {{ store.data.settings.speak ? 'on' : 'off' }}.</span>
        <span>Telegram: {{ store.data.settings.telegram ? 'connected' : 'not set up' }}.</span>
      </div>
    </nav>
    <main class="main">
      <div class="banner" role="alert" v-if="store.error">{{ store.error }} <a href="#/settings" v-if="page.name !== 'settings'" style="text-decoration:underline">Open Settings</a></div>
      <overview v-if="page.name === 'overview'"></overview>
      <session-detail v-else-if="page.name === 'session'" :id="page.id" :key="page.id"></session-detail>
      <persona v-else-if="page.name === 'persona'"></persona>
      <settings v-else></settings>
    </main>
  </div>`,
};

createApp(App).mount('#app');
