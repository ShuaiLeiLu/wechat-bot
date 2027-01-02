<script setup>
import { computed, onMounted, ref } from "vue";
import {
  Users,
  RefreshCw,
  Search,
  MessagesSquare,
  Dices,
  CalendarCheck,
  Smile,
  Soup,
  Sparkles,
} from "@lucide/vue";
import { botApi } from "@/api/v1";
import { useModuleI18n } from "@/i18n/composables";

const props = defineProps({
  botId: { type: String, required: true },
  draft: { type: Object, required: true },
  tab: { type: String, required: true },
  saving: Boolean,
});
const { tm: t } = useModuleI18n("features/platform/pad");
const catalogue = ref([]);
const options = ref({});
const query = ref("");
const selectedOnly = ref(false);
const busy = ref(false);
const warning = ref("");
const updated = ref("");
const activities = [
  ["points", CalendarCheck, "/签到  /积分"],
  ["fortune", Dices, "/今日运势"],
  ["meme", Smile, "/斗图 好耶"],
  ["soup", Soup, "/开始海龟汤  /海龟汤提问"],
];
const modes = ["mention_commands", "mention", "commands", "all"];
const selected = computed(() => new Set(props.draft.pad_groups || []));
const rows = computed(() => {
  const map = new Map(catalogue.value.map((group) => [group.id, group]));
  for (const id of selected.value) {
    if (!map.has(id)) map.set(id, { id, missing: true });
  }
  return [...map.values()].filter((group) => {
    const match = [group.id, group.name, group.alias]
      .join(" ")
      .toLowerCase()
      .includes((query.value || "").trim().toLowerCase());
    return match && (!selectedOnly.value || selected.value.has(group.id));
  });
});
const models = computed(() => [
  {
    title:
      t("inherit") +
      (options.value.default_model ? " · " + options.value.default_model : ""),
    value: "",
  },
  ...(options.value.models || []).map((id) => ({ title: id, value: id })),
]);
const defaults = computed(
  () => options.value.model_options?.[props.draft.pad_model],
);
const tuning = computed(
  () => props.draft.pad_tuning?.[props.draft.pad_model] || defaults.value,
);
const inviteGroupItems = computed(() => {
  const list = catalogue.value.map((group) => ({
    title: group.name
      ? `${group.name}${group.count != null ? ` (${group.count}人)` : ""}`
      : group.id,
    subtitle: group.id,
    value: group.id,
  }));
  const current = props.draft.pad_invite_group;
  if (current && !list.some((item) => item.value === current)) {
    list.unshift({ title: current, subtitle: t("retained"), value: current });
  }
  return list;
});
const holidayGroupItems = computed(() => {
  const list = catalogue.value.map((group) => ({
    title: group.name
      ? `${group.name}${group.count != null ? ` (${group.count}人)` : ""}`
      : group.id,
    subtitle: group.id,
    value: group.id,
  }));
  for (const id of props.draft.pad_holiday_groups || []) {
    if (id && !list.some((item) => item.value === id)) {
      list.unshift({ title: id, subtitle: t("retained"), value: id });
    }
  }
  return list;
});
const upcomingHolidays = computed(() => options.value.upcoming_holidays || []);
const delayInvalid = computed(() => {
  if (!props.draft.pad_auto_accept_friend) return false;
  const val = Number(props.draft.pad_auto_accept_delay);
  return !Number.isInteger(val) || val < 0 || val > 60;
});
const inviteInvalid = computed(
  () =>
    Boolean(props.draft.pad_invite_enabled) &&
    (!props.draft.pad_invite_group ||
      !(props.draft.pad_invite_keywords || []).some(
        (kw) => typeof kw === "string" && kw.trim().length > 0,
      )),
);
const invalid = computed(
  () =>
    delayInvalid.value ||
    inviteInvalid.value ||
    Object.entries(props.draft.pad_tuning || {}).some(
      ([key, entry]) =>
        !Number.isInteger(entry.context) ||
        entry.context < 1 ||
        entry.context > (options.value.model_options?.[key]?.limit || 1048576),
    ),
);
defineExpose({ invalid });
function resetTuning() {
  delete props.draft.pad_tuning[props.draft.pad_model];
}
function setTuning(field, value) {
  const { thinking, effort, context } = tuning.value;
  const next = { thinking, effort, context, [field]: value };
  if (Object.keys(next).every((key) => next[key] === defaults.value[key])) {
    resetTuning();
  } else {
    props.draft.pad_tuning[props.draft.pad_model] = next;
  }
}
const personas = computed(() => [
  { title: t("custom"), value: "" },
  ...(options.value.personas || []).map((p) => ({ title: p.id, value: p.id })),
]);
const persona = computed(() =>
  options.value.personas?.find((p) => p.id === props.draft.pad_persona),
);
async function load(force = false) {
  if (busy.value) return;
  if (force) busy.value = true;
  warning.value = "";
  try {
    const { data } = await botApi.wechatSettings(props.botId, force);
    if (data.status !== "ok") throw new Error("Settings unavailable");
    options.value = data.data;
    if (!Array.isArray(data.data.groups)) throw new Error("Groups unavailable");
    catalogue.value = data.data.groups;
    if (!data.data.complete && catalogue.value.length > 0) {
      warning.value = "partial";
    }
    const ts = Number(data.data.updated_at);
    updated.value =
      Number.isFinite(ts) && ts > 0
        ? new Date(ts * 1000).toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
          })
        : "";
  } catch {
    if (force) warning.value = "failed";
  } finally {
    busy.value = false;
  }
}
onMounted(() => load(false));
</script>

<template>
  <div v-show="tab !== 'access'" class="pad" :inert="saving">
    <section v-show="tab === 'groups'">
      <div class="row head">
        <div>
          <h3>
            {{ t("choose") }}
            <span class="count">{{ t("enabled", { n: selected.size }) }}</span>
          </h3>
          <p>{{ t("groupsHint") }}</p>
        </div>
        <v-btn
          variant="text"
          color="primary"
          rounded="lg"
          size="small"
          :loading="busy"
          @click="load(true)"
        >
          <RefreshCw :size="15" class="mr-2" />{{ t("refresh") }}
        </v-btn>
      </div>
      <div class="row toolbar">
        <v-text-field
          v-model="query"
          :placeholder="t('search')"
          :aria-label="t('search')"
          clearable
          density="compact"
          variant="outlined"
          rounded="lg"
          hide-details
          @click:clear="query = ''"
        >
          <template #prepend-inner><Search :size="17" class="mr-1" /></template>
        </v-text-field>
        <v-btn-toggle
          v-model="selectedOnly"
          mandatory
          density="compact"
          variant="outlined"
          rounded="lg"
          color="primary"
        >
          <v-btn :value="false" size="small">{{ t("allGroups") }}</v-btn>
          <v-btn :value="true" size="small">{{ t("onlyEnabled") }}</v-btn>
        </v-btn-toggle>
      </div>
      <v-progress-linear v-if="busy" indeterminate color="primary" />
      <v-alert
        v-if="warning"
        class="mb-3"
        type="warning"
        density="compact"
        variant="tonal"
        >{{ t(warning) }}</v-alert
      >
      <div v-if="rows.length" class="rooms">
        <label
          v-for="group in rows"
          :key="group.id"
          class="room"
          :class="{ active: selected.has(group.id) }"
        >
          <input
            v-model="draft.pad_groups"
            type="checkbox"
            :value="group.id"
            :aria-label="group.name || group.id"
          />
          <span class="room-icon"><Users :size="18" /></span>
          <span class="room-copy">
            <strong>{{ group.name || t("unknown") }}</strong
            ><span v-if="group.alias" class="alias"> · {{ group.alias }}</span>
            <small>{{ group.id }}</small>
          </span>
          <span v-if="group.missing" class="members">{{ t("retained") }}</span>
          <span v-else class="members">{{
            group.count != null ? t("members", { n: group.count }) : "—"
          }}</span>
        </label>
      </div>
      <p v-else-if="!busy && !warning" class="empty">
        {{ catalogue.length === 0 && !query ? t("emptyNoCache") : t("empty") }}
      </p>
      <div class="row foot">
        <small
          >{{ t("total", { n: catalogue.length }) }}
          {{ updated && " · " + t("updated", { time: updated }) }}</small
        >
        <small>{{ t("saveHint") }}</small>
      </div>
    </section>
    <section v-show="tab === 'reply'">
      <h3>{{ t("private") }}</h3>
      <p>{{ t("privateHint") }}</p>
      <v-select
        v-model="draft.pad_private"
        class="my-3"
        :aria-label="t('private')"
        :items="
          ['off', 'selected', 'all'].map((key) => ({
            title: t(`private_${key}`),
            value: key,
          }))
        "
        variant="outlined"
        density="comfortable"
        hide-details
      />
      <v-combobox
        v-if="draft.pad_private === 'selected'"
        v-model="draft.pad_friends"
        chips
        multiple
        closable-chips
        :label="t('friends')"
        :hint="t('friendHint')"
        persistent-hint
        :error="!draft.pad_friends?.length"
        variant="outlined"
        density="comfortable"
      />
      <v-divider class="my-5" />
      <div class="row">
        <div>
          <h3>{{ t("autoAccept") }}</h3>
          <p>{{ t("autoAcceptHint") }}</p>
        </div>
        <v-switch
          v-model="draft.pad_auto_accept_friend"
          :aria-label="t('autoAccept')"
          density="compact"
          hide-details
          inset
          color="success"
          class="toggle"
        />
      </div>
      <v-text-field
        v-if="draft.pad_auto_accept_friend"
        :model-value="draft.pad_auto_accept_delay"
        @update:model-value="
          draft.pad_auto_accept_delay =
            $event === '' ? 0 : Math.trunc(Number($event))
        "
        type="number"
        inputmode="numeric"
        min="0"
        max="60"
        step="1"
        class="mt-3"
        :label="t('autoAcceptDelay')"
        :hint="t('autoAcceptDelayHint')"
        persistent-hint
        suffix="s"
        variant="outlined"
        density="comfortable"
        :error="delayInvalid"
      />
      <v-divider class="my-5" />
      <div class="row">
        <div>
          <h3>{{ t("autoInvite") }}</h3>
          <p>{{ t("autoInviteHint") }}</p>
        </div>
        <v-switch
          v-model="draft.pad_invite_enabled"
          :aria-label="t('autoInvite')"
          density="compact"
          hide-details
          inset
          color="success"
          class="toggle"
        />
      </div>
      <div v-if="draft.pad_invite_enabled" class="mt-3">
        <v-alert
          v-if="draft.pad_private === 'off'"
          type="warning"
          density="compact"
          variant="tonal"
          class="mb-3"
          >{{ t("autoInvitePrivateWarn") }}</v-alert
        >
        <v-autocomplete
          v-model="draft.pad_invite_group"
          :items="inviteGroupItems"
          item-title="title"
          item-value="value"
          :label="t('inviteGroup')"
          :placeholder="t('inviteGroupPlaceholder')"
          :hint="t('inviteGroupHint')"
          persistent-hint
          clearable
          variant="outlined"
          density="comfortable"
          :error="!draft.pad_invite_group"
          class="mb-3"
        >
          <template #item="{ props: itemProps, item }">
            <v-list-item
              v-bind="itemProps"
              :subtitle="item.raw.subtitle"
            />
          </template>
        </v-autocomplete>
        <v-combobox
          v-model="draft.pad_invite_keywords"
          chips
          multiple
          closable-chips
          :label="t('inviteKeywords')"
          :hint="t('inviteKeywordsHint')"
          persistent-hint
          :error="
            !(draft.pad_invite_keywords || []).some(
              (kw) => typeof kw === 'string' && kw.trim().length > 0,
            )
          "
          variant="outlined"
          density="comfortable"
          class="mb-3"
        />
        <v-text-field
          v-model="draft.pad_invite_reply"
          :label="t('inviteReply')"
          :placeholder="t('inviteReplyPlaceholder')"
          :hint="t('inviteReplyHint')"
          persistent-hint
          maxlength="500"
          variant="outlined"
          density="comfortable"
        />
      </div>
      <v-divider class="my-5" />
      <h3>{{ t("groupPolicy") }}</h3>
      <p>{{ t("groupHint") }}</p>
      <div class="modes">
        <label
          v-for="mode in modes"
          :key="mode"
          class="choice"
          :class="{ active: draft.pad_reply === mode }"
        >
          <input
            v-model="draft.pad_reply"
            type="radio"
            :value="mode"
            name="pad-reply"
          />
          <span
            ><strong>{{ t(mode) }}</strong
            ><small>{{ t(mode + "Hint") }}</small></span
          >
        </label>
      </div>
      <v-alert
        v-if="draft.pad_reply === 'all'"
        type="warning"
        density="compact"
        variant="tonal"
        class="mt-3"
        >{{ t("allWarning") }}</v-alert
      >
    </section>
    <section v-show="tab === 'ai'">
      <h3>{{ t("model") }}</h3>
      <p>{{ t("modelHint") }}</p>
      <v-select
        v-model="draft.pad_model"
        :items="models"
        :aria-label="t('model')"
        variant="outlined"
        density="comfortable"
        class="mt-3"
        hide-details
      />
      <div v-if="defaults && tuning" class="tuning">
        <div v-if="defaults.thinking !== null" class="reasoning">
          <div class="row">
            <div>
              <strong>{{ t("thinking") }}</strong>
              <small>{{ t("thinkingHint") }}</small>
            </div>
            <v-switch
              :model-value="tuning.thinking"
              @update:model-value="setTuning('thinking', $event)"
              :aria-label="t('thinking')"
              density="compact"
              hide-details
              inset
              color="success"
              class="toggle"
            />
          </div>
          <div class="row">
            <strong>{{ t("effort") }}</strong>
            <v-btn-toggle
              :model-value="tuning.effort"
              @update:model-value="setTuning('effort', $event)"
              :disabled="!tuning.thinking"
              :aria-label="t('effort')"
              color="primary"
              rounded="lg"
              mandatory
              variant="outlined"
              density="compact"
            >
              <v-btn
                v-for="level in ['low', 'high', 'max']"
                :key="level"
                :value="level"
                size="small"
                class="text-none"
                >{{ t(level) }}</v-btn
              >
            </v-btn-toggle>
          </div>
        </div>
        <div class="row context-setting">
          <div>
            <strong>{{ t("context") }}</strong>
            <small>{{
              t("contextHint", { max: defaults.limit.toLocaleString() })
            }}</small>
          </div>
          <v-text-field
            :model-value="tuning.context || ''"
            @update:model-value="setTuning('context', Number($event))"
            type="number"
            inputmode="numeric"
            min="1"
            :max="defaults.limit"
            step="1"
            density="compact"
            :aria-label="t('context')"
            variant="outlined"
            suffix="tokens"
            class="token-count"
            hide-details
            :error="invalid"
          />
        </div>
        <div class="row">
          <small v-if="invalid" role="alert" class="text-error">{{
            t("invalid")
          }}</small>
          <small v-else>{{ t("scope") }}</small>
          <v-btn
            size="small"
            variant="text"
            color="primary"
            :disabled="!draft.pad_tuning?.[draft.pad_model]"
            @click="resetTuning"
            >{{ t("reset") }}</v-btn
          >
        </div>
      </div>
      <p v-else-if="!draft.pad_model">{{ t("pickModel") }}</p>
      <v-divider class="my-5" />
      <h3>{{ t("persona") }}</h3>
      <p>{{ t("personaHint") }}</p>
      <v-select
        v-model="draft.pad_persona"
        :items="personas"
        :aria-label="t('persona')"
        variant="outlined"
        class="mt-3 mb-4"
        density="comfortable"
        hide-details
      />
      <v-textarea
        v-if="draft.pad_persona"
        :model-value="persona?.prompt"
        :label="t('preview')"
        readonly
        rows="5"
        auto-grow
        variant="outlined"
        hide-details
      />
      <v-textarea
        v-else
        v-model="draft.pad_prompt"
        :label="t('prompt')"
        :placeholder="options.default_prompt || t('placeholder')"
        :hint="t('promptHint')"
        persistent-hint
        counter="8000"
        maxlength="8000"
        rows="5"
        auto-grow
        variant="outlined"
      />
      <div class="links">
        <router-link to="/providers">{{ t("providers") }} ↗</router-link
        ><router-link to="/persona">{{ t("library") }} ↗</router-link>
      </div>
    </section>
    <section v-show="tab === 'games'">
      <h3>{{ t("games") }}</h3>
      <p>{{ t("gamesHint") }}</p>
      <div class="rooms mt-4">
        <div class="room" v-for="[key, icon, example] in activities" :key="key">
          <span class="room-icon"><component :is="icon" :size="19" /></span>
          <span class="room-copy"
            ><strong>{{ t(key) }}</strong
            ><small>{{ example }}</small></span
          >
          <v-switch
            v-model="draft['pad_' + key]"
            :aria-label="t(key)"
            density="compact"
            hide-details
            inset
            color="success"
            class="toggle"
          />
        </div>
      </div>
      <p class="menu"><MessagesSquare :size="16" />{{ t("menu") }}</p>
    </section>
    <section v-show="tab === 'holidays'">
      <div class="row">
        <div>
          <h3>{{ t("holidayTitle") }}</h3>
          <p>{{ t("holidayHint") }}</p>
        </div>
        <v-switch
          v-model="draft.pad_holiday_enabled"
          :aria-label="t('holidayTitle')"
          density="compact"
          hide-details
          inset
          color="success"
          class="toggle"
        />
      </div>
      <div v-if="draft.pad_holiday_enabled" class="mt-4">
        <v-alert
          v-if="!(draft.pad_holiday_groups?.length || draft.pad_groups?.length)"
          type="warning"
          density="compact"
          variant="tonal"
          class="mb-4"
          >{{ t("holidayNoGroupWarn") }}</v-alert
        >
        <div class="row mb-4">
          <div>
            <strong>{{ t("holidayAi") }}</strong>
            <small>{{ t("holidayAiHint") }}</small>
          </div>
          <v-switch
            v-model="draft.pad_holiday_ai"
            :aria-label="t('holidayAi')"
            density="compact"
            hide-details
            inset
            color="success"
            class="toggle"
          />
        </div>
        <v-autocomplete
          v-model="draft.pad_holiday_groups"
          :items="holidayGroupItems"
          item-title="title"
          item-value="value"
          chips
          multiple
          closable-chips
          clearable
          :label="t('holidayGroups')"
          :placeholder="t('holidayGroupsPlaceholder')"
          :hint="t('holidayGroupsHint')"
          persistent-hint
          variant="outlined"
          density="comfortable"
          class="mb-4"
        >
          <template #item="{ props: itemProps, item }">
            <v-list-item
              v-bind="itemProps"
              :subtitle="item.raw.subtitle"
            />
          </template>
        </v-autocomplete>
        <v-textarea
          v-model="draft.pad_holiday_template"
          :label="
            draft.pad_holiday_ai
              ? t('holidayAiStyle')
              : t('holidayTemplate')
          "
          :placeholder="
            draft.pad_holiday_ai
              ? t('holidayAiStylePlaceholder')
              : t('holidayTemplatePlaceholder')
          "
          :hint="
            draft.pad_holiday_ai
              ? t('holidayAiStyleHint')
              : t('holidayTemplateHint')
          "
          persistent-hint
          counter="1000"
          maxlength="1000"
          rows="4"
          auto-grow
          variant="outlined"
        />
      </div>
      <div v-if="upcomingHolidays.length" class="mt-5">
        <div class="row mb-2">
          <strong>{{ t("holidayUpcoming") }}</strong>
          <small>{{ t("holidayScheduleNote") }}</small>
        </div>
        <div class="rooms">
          <div
            v-for="item in upcomingHolidays"
            :key="item.date"
            class="room"
          >
            <span class="room-icon"><Sparkles :size="17" /></span>
            <span class="room-copy">
              <strong>{{ item.name }}</strong>
              <small>{{ item.date }} 00:00 (Asia/Shanghai)</small>
            </span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.tuning {
  margin-top: 14px;
  border: 1px solid var(--line);
  padding: 4px 16px 8px;
  border-radius: 12px;
}
.tuning .row {
  padding: 9px 0;
  gap: 8px;
}
.tuning .reasoning .row,
.context-setting {
  border-bottom: 1px solid var(--line);
}
.tuning > .row:last-child {
  padding-bottom: 0;
}
.tuning .token-count {
  flex: 0 1 195px;
  min-width: 156px;
}
.tuning .v-btn {
  letter-spacing: 0;
}

.pad {
  --line: rgba(var(--v-theme-on-surface), 0.12);
  --muted: rgba(var(--v-theme-on-surface), 0.65);
  --green: #118558;
  padding: 22px 24px 26px;
  font-size: 14px;
  line-height: 1.55;
}
.v-theme--dark .pad {
  --green: #55d5a3;
}
.row,
.room,
.choice,
.menu,
.links {
  display: flex;
  align-items: center;
  gap: 14px;
}
.row {
  justify-content: space-between;
  flex-wrap: wrap;
}
.pad h3 {
  font-size: 16px;
  font-weight: 650;
  line-height: 1.6;
}
.pad p,
small,
.members,
.alias {
  color: var(--muted);
  font-size: 13px;
}
.pad p {
  margin: 4px 0 0;
}
.count {
  display: inline-block;
  font-size: 12px;
  border-radius: 6px;
  padding: 1px 8px;
  margin-left: 6px;
  background: rgba(20, 169, 106, 0.11);
  color: var(--green);
  font-weight: 600;
}
.toolbar {
  margin: 18px 0 14px;
  gap: 10px;
}
.toolbar .v-input {
  min-width: 180px;
}
.rooms,
.choice {
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
}
.room,
.choice {
  padding: 13px 16px;
  min-height: 67px;
}
label {
  cursor: pointer;
}
label:hover {
  background: rgba(var(--v-theme-on-surface), 0.04);
}
label.active {
  background: rgba(20, 169, 106, 0.065);
}
.room + .room {
  border-top: 1px solid var(--line);
}
.room-icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  color: var(--muted);
  background: rgba(var(--v-theme-on-surface), 0.055);
  border-radius: 10px;
  flex: none;
}
.active .room-icon {
  background: rgba(20, 169, 106, 0.13);
  color: var(--green);
}
.room-copy {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.pad small {
  display: block;
  font-size: 12px;
  margin-top: 2px;
}
.pad strong {
  font-weight: 600;
}
.members {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.pad input {
  appearance: auto;
  accent-color: var(--green);
  width: 17px;
  height: 17px;
  cursor: pointer;
  flex: none;
}
.foot {
  margin-top: 10px;
  gap: 6px;
}
.modes {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin-top: 14px;
}
.choice.active {
  border-color: var(--green);
}
.toggle {
  flex: none;
}
.menu,
.links {
  margin-top: 16px !important;
  gap: 10px;
}
.links a {
  color: rgb(var(--v-theme-primary));
  text-decoration: none;
}
.empty {
  padding: 32px;
  text-align: center;
}
@container (max-width:560px) {
  .pad {
    padding: 16px;
  }
  .room,
  .choice {
    padding: 12px;
    gap: 10px;
  }
  .modes {
    grid-template-columns: 1fr;
  }
  .room-icon {
    display: none;
  }
  .head {
    gap: 6px;
  }
  .head > div {
    flex: 1;
  }
  .toolbar .v-input {
    flex: 1 1 100%;
  }
  .foot {
    align-items: start;
  }
}
</style>
