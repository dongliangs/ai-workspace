<template>
  <div class="chat-page">
    <!-- 主体：顶部上下文 + 会话信息头 + 欢迎态 / 对话态，可滚动 -->
    <div
      ref="bodyRef"
      class="chat-body"
      @scroll="onBodyScroll"
    >
      <!-- 顶部上下文插槽：知识库问答的知识库信息头卡 -->
      <slot name="header" />

      <!-- 会话信息头：本次聊天的标题与模式（知识库问答由上方头卡承载，不重复展示） -->
      <ChatHeader
        v-if="mode !== 'knowledge' && chatStore.currentSession"
        :title="chatStore.currentSession.title"
        :type="sessionType"
      />

      <!-- 欢迎态 -->
      <ChatWelcome
        v-if="!messages.length"
        :title="resolvedWelcome.title"
        :sub="resolvedWelcome.sub"
        :suggestions="suggestions"
        @select="onSuggestion"
      />

      <!-- 对话态：消息流（按 role 分发 UserMessage / AssistantMessage） -->
      <MessageList
        v-else
        :messages="messages"
        :user-initial="userInitial"
        :is-agent-mode="isAgentMode"
        :loading="loading"
        @copy="onCopy"
        @retry="onRegenerate"
      />
    </div>

    <!-- 输入栏（断网条 / 文件上传 / 胶囊输入框 / 上下行动区 slot） -->
    <ChatInputBar
      v-model:input="input"
      v-model:attachments="attachments"
      :offline="offline"
      :loading="loading || recovering"
      :placeholder="resolvedPlaceholder"
      :can-send="canSend"
      :allow-upload="mode !== 'knowledge'"
      @submit="onSend()"
      @stop="stop"
      @uploading-change="(v: boolean) => (hasUploading = v)"
    >
      <!-- 输入框内部：已选工具高亮文字（加粗 + x 移除，跟在文字后面） -->
      <template #pill-chips>
        <div
          v-if="mode === 'agent' && selectedToolChips.length"
          class="tool-tags"
        >
          <span
            v-for="t in selectedToolChips"
            :key="t.id"
            class="tool-tag"
          >
            <span class="tool-tag-name">{{ t.name }}</span>
            <button
              type="button"
              class="tool-tag-x"
              :title="`移除 ${t.name}`"
              @click="removeTool(t.id)"
            >
              <X class="w-3 h-3" />
            </button>
          </span>
        </div>
      </template>

      <!-- 输入框上方：知识库上下文 chip 等 -->
      <template #before-input>
        <slot name="input-before" />
      </template>

      <!-- 输入框下方：选择工具 / 绑定知识库（仅 Agent 模式） -->
      <template #actions>
        <div
          v-if="mode === 'agent'"
          class="input-actions-row"
        >
          <div class="action-item">
            <button
              type="button"
              class="ghost-btn"
              :class="{ 'ghost-active': toolPopoverOpen }"
              @click="toggleToolPopover"
            >
              <Wrench class="w-3.5 h-3.5" />
              <span>选择工具</span>
              <ChevronDown class="w-3 h-3" />
            </button>

            <!-- 工具选择下拉 -->
            <transition name="dropdown">
              <div
                v-if="toolPopoverOpen"
                class="tool-popover"
              >
                <div class="tool-popover-title">
                  选择 Agent 可用工具
                </div>
                <label
                  v-for="t in availableTools"
                  :key="t.id"
                  class="tool-option"
                >
                  <input
                    v-model="selectedTools"
                    type="checkbox"
                    :value="t.id"
                  >
                  <component
                    :is="t.icon"
                    class="w-4 h-4"
                  />
                  <span class="tool-option-name">{{ t.name }}</span>
                  <span class="tool-option-desc">{{ t.desc }}</span>
                </label>
              </div>
            </transition>
          </div>

          <!-- 知识库绑定：选择后随消息发送 kb_id，Agent 可调用 knowledge_search 检索 -->
          <div class="action-item">
            <button
              type="button"
              class="ghost-btn"
              :class="{ 'ghost-active': agentKbId != null }"
              @click="toggleKbPopover"
            >
              <BookOpen class="w-3.5 h-3.5" />
              <span>{{ agentKbName }}</span>
              <ChevronDown class="w-3 h-3" />
            </button>

            <!-- 知识库选择下拉 -->
            <transition name="dropdown">
              <div
                v-if="kbPopoverOpen"
                class="tool-popover kb-popover"
              >
                <div class="tool-popover-title">
                  选择 Agent 检索的知识库
                </div>
                <div
                  v-if="!kbOptions.length"
                  class="kb-empty"
                >
                  暂无知识库，请先在「知识库」页创建并上传文档
                </div>
                <button
                  v-for="kb in kbOptions"
                  :key="kb.id"
                  type="button"
                  class="kb-option"
                  :class="{ 'is-selected': agentKbId === kb.id }"
                  @click="selectKb(kb.id)"
                >
                  <component
                    :is="agentKbId === kb.id ? Check : BookOpen"
                    class="w-4 h-4"
                  />
                  <span class="tool-option-name">{{ kb.name }}</span>
                  <span class="tool-option-desc">{{ kb.doc_count }} 篇文档</span>
                </button>
                <div class="kb-popover-tip">
                  绑定后 Agent 可调用知识库检索工具；点击已选项可取消绑定
                </div>
              </div>
            </transition>
          </div>
        </div>
      </template>
    </ChatInputBar>

    <!-- 点击外部关闭工具/知识库弹出层 -->
    <div
      v-if="toolPopoverOpen || kbPopoverOpen"
      class="popover-backdrop"
      @click="toolPopoverOpen = false; kbPopoverOpen = false"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, nextTick, watch, onMounted, onBeforeUnmount } from 'vue'
import { Wrench, ChevronDown, BookOpen, Check, X } from 'lucide-vue-next'
import { useAuthStore } from '@/stores/auth'
import { useChatStore } from '@/stores/chat'
import { useKnowledgeBaseStore } from '@/stores/knowledgeBase'
import ChatHeader from './ChatHeader.vue'
import ChatWelcome from './ChatWelcome.vue'
import MessageList from './MessageList.vue'
import ChatInputBar from './ChatInputBar.vue'
import { useChatMode, type ChatMode } from '@/composables/chat/useChatMode'
import { useChatMessages } from '@/composables/chat/useChatMessages'
import { useStreamReply } from '@/composables/chat/useStreamReply'
import { trackEvent } from '@/utils/observability'
import type { Conversation } from '@/api/conversation'
import type { ChatMessage, MessageAttachment, Suggestion } from './types'

// 多词组件名：满足 vue/multi-word-component-names，且便于 devtools 识别
defineOptions({ name: 'ChatWorkspace' })

const props = defineProps<{
  /** 视图模式：普通聊天 / Agent / 知识库问答 */
  mode: ChatMode
  /** 知识库 id（knowledge 模式传入，作为问答检索范围） */
  knowledgeBaseId?: number
  /** 知识库绑定的问答会话 id（knowledge 模式传入，恢复历史消息） */
  knowledgeConversationId?: number
  /** 欢迎标题覆盖（知识库模式按具体知识库名称动态展示） */
  welcomeTitle?: string
  /** 欢迎副标题覆盖 */
  welcomeSub?: string
  /** 输入框占位符覆盖 */
  placeholder?: string
}>()

/* ------------------------------------------------------------------ */
/*  状态                                                              */
/* ------------------------------------------------------------------ */
const authStore = useAuthStore()
const chatStore = useChatStore()
const userInitial = computed(() => authStore.user?.nickname?.substring(0, 1) || '我')

/**
 * 知识库问答会话 id：该模式下会话由后端在首次提问时创建，
 * 前端不预建（避免在普通会话列表里插入空会话），这里只记录后端回传的 id 供后续消息复用。
 */
const knowledgeConvId = ref<number | null>(null)

/**
 * 首条消息标题缓存：一体化接口创建会话后，用发送时的用户输入生成侧栏标题。
 * 回调发生在流式过程中，无法再拿到当时的输入，因此先暂存。
 */
let pendingConversationTitle = ''

/* 模式配置（欢迎态 / 建议卡 / 占位符 / Agent 工具选择） */
const {
  isAgentMode,
  currentType,
  sessionType,
  suggestions,
  welcome,
  placeholder,
  availableTools,
  selectedTools,
  toolPopoverOpen,
} = useChatMode(props.mode)

const resolvedWelcome = computed(() => ({
  title: props.welcomeTitle ?? welcome.title,
  sub: props.welcomeSub ?? welcome.sub,
}))
const resolvedPlaceholder = computed(() => props.placeholder ?? placeholder)

/* ------------------------------------------------------------------ */
/*  Agent 模式：知识库绑定                                            */
/* ------------------------------------------------------------------ */
const kbStore = useKnowledgeBaseStore()

/**
 * Agent 绑定的知识库 id：随每条消息发送 kb_id（服务端校验归属后注入
 * AgentContext，对 LLM 不可见）。绑定会持久化到会话：切换/重进会话时
 * 由 loadConversation 的元信息回调恢复（见 restoreAgentKb）。
 */
const agentKbId = ref<number | null>(null)
const kbPopoverOpen = ref(false)

/** 知识库下拉选项（复用 kbStore 列表缓存） */
const kbOptions = computed(() => kbStore.bases?.items ?? [])

/** 绑定按钮文案：绑定后显示知识库名称 */
const agentKbName = computed(
  () => kbOptions.value.find((kb) => kb.id === agentKbId.value)?.name ?? '知识库',
)

/** 打开/关闭知识库下拉（与工具下拉互斥） */
function toggleKbPopover() {
  kbPopoverOpen.value = !kbPopoverOpen.value
  if (kbPopoverOpen.value) {
    toolPopoverOpen.value = false
    // 空闲预取可能尚未执行（或已跳过）：首次打开下拉时按需补齐，避免空列表
    if (!kbStore.bases && !kbStore.loading) kbStore.fetchAll()
  }
}

/** 打开/关闭工具下拉（与知识库下拉互斥） */
function toggleToolPopover() {
  toolPopoverOpen.value = !toolPopoverOpen.value
  if (toolPopoverOpen.value) kbPopoverOpen.value = false
}

/** 已选工具 chips 数据（id → 中文名称，用于输入框内高亮展示） */
const selectedToolChips = computed(() =>
  availableTools
    .filter((t) => selectedTools.value.includes(t.id))
    .map((t) => ({ id: t.id, name: t.name })),
)

/** 移除已选工具（同步取消工具下拉中的勾选） */
function removeTool(id: string) {
  selectedTools.value = selectedTools.value.filter((t) => t !== id)
}

/**
 * 选择/取消绑定知识库（点击已选项取消）。
 * 绑定时若用户已用工具白名单且未勾选 knowledge_search，自动补选，
 * 避免显式工具列表把检索工具排除在外。
 */
function selectKb(id: number) {
  agentKbId.value = agentKbId.value === id ? null : id
  if (
    agentKbId.value != null &&
    selectedTools.value.length &&
    !selectedTools.value.includes('knowledge_search')
  ) {
    selectedTools.value.push('knowledge_search')
  }
  kbPopoverOpen.value = false
}

// 绑定的知识库被删除时清除选择，避免后续消息携带失效 kb_id
watch(kbOptions, (items) => {
  if (agentKbId.value != null && !items.some((kb) => kb.id === agentKbId.value)) {
    agentKbId.value = null
  }
})

/**
 * 会话元信息回调：恢复 Agent 会话持久化的知识库绑定。
 * 绑定恢复后若已用工具白名单且未勾选 knowledge_search，自动补选
 * （与手动绑定行为一致，避免白名单把检索工具排除）。
 */
function restoreAgentKb(conv: Conversation) {
  if (props.mode !== 'agent') return
  agentKbId.value = conv.knowledge_base_id ?? null
  if (
    agentKbId.value != null &&
    selectedTools.value.length &&
    !selectedTools.value.includes('knowledge_search')
  ) {
    selectedTools.value.push('knowledge_search')
  }
}

/* 滚动容器 + 滚动到底部（先于 useChatMessages 定义，供其历史加载后滚动） */
const bodyRef = ref<HTMLElement | null>(null)
const followOutput = ref(true)

function scrollToBottom() {
  nextTick(() => {
    const el = bodyRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

function onBodyScroll() {
  const el = bodyRef.value
  if (!el) return
  followOutput.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

function scrollToOutput() {
  if (followOutput.value) scrollToBottom()
}

/* 消息 / 输入 / 附件状态 + 历史会话加载 */
const {
  messages,
  input,
  attachments,
  hasUploading,
  historyLoading,
  uid,
  now,
  loadConversation,
} = useChatMessages(scrollToBottom)

/* 流式回复（普通 Chat / Agent / 知识库问答）+ loading / 停止 */
const {
  loading,
  stop,
  dispose,
  runReply,
  recoverPendingGeneration,
  retryPendingCancellations,
} = useStreamReply({
  messages,
  uid,
  now,
  scrollToBottom: scrollToOutput,
  mode: props.mode,
  selectedTools,
  // 知识库问答：把检索范围带给问答接口
  knowledgeBaseId: () => props.knowledgeBaseId ?? null,
  // 知识库问答：记录后端创建的会话 id
  onKnowledgeConversation: (id) => {
    knowledgeConvId.value = id
  },
  // Agent 模式：绑定知识库随消息发送（服务端校验归属后注入 AgentContext）
  agentKnowledgeBaseId: () => agentKbId.value,
  // 新建会话由后端一体化接口创建并通过首帧回传 id（TTFT 优化）
  onConversationCreated: (id) => {
    trackEvent('conversation_create', {
      mode: props.mode,
      conversation_id: id,
      is_integrated: true,
    })
    if (props.mode === 'knowledge') {
      knowledgeConvId.value = id
      return
    }
    chatStore.adoptSession(id, pendingConversationTitle, currentType.value)
  },
  // TTFT 分维度：知识库问答或 Agent 绑定知识库都记为“已绑定知识库”
  isKnowledgeBound: () => props.mode === 'knowledge' || agentKbId.value != null,
  onBeforeRecovery: async (id) => {
    if (props.mode === 'knowledge') {
      knowledgeConvId.value = id
    } else {
      chatStore.adoptSession(id, pendingConversationTitle, currentType.value)
    }
    await loadConversation(id, restoreAgentKb)
  },
})

/** 网络状态：断网时输入栏上方显示警告条，并阻止发送新消息 */
const offline = ref(typeof navigator !== 'undefined' ? !navigator.onLine : false)
const recovering = ref(false)
const recoverAfterStream = ref(false)
let queuedRecoveryConversationId: number | null | undefined
let workspaceUnmounted = false

function currentConversationId(): number | null {
  if (props.mode === 'knowledge') {
    return knowledgeConvId.value ?? props.knowledgeConversationId ?? null
  }
  return chatStore.currentId
}

async function tryRecoverPendingGeneration(
  targetConversationId: number | null = currentConversationId(),
): Promise<boolean> {
  if (workspaceUnmounted) return false
  if (recovering.value) {
    queuedRecoveryConversationId = targetConversationId
    return false
  }
  if (loading.value || offline.value) return false
  recovering.value = true
  try {
    const cancellationRetry = await retryPendingCancellations()
    if (cancellationRetry.failed > 0) {
      ElMessage.warning('部分停止请求仍未送达，下次联网时会继续重试')
    }
    if (workspaceUnmounted) return true
    const result = await recoverPendingGeneration({
      conversationId: targetConversationId,
      skipCancellationRetry: cancellationRetry.attempted > 0,
    })
    if (!result) return false

    if (result.status === 'cancelling') {
      if (cancellationRetry.failed === 0) {
        ElMessage.warning('停止请求尚未送达，下次联网时会重试取消')
      }
    } else if (result.status === 'unavailable') {
      ElMessage.warning('检测到未完成的回答，网络恢复后将自动续接')
      return true
    }
    if (result.status === 'missing') return false

    const conversationId = result.conversationId
    if (conversationId != null) {
      if (props.mode === 'knowledge') {
        knowledgeConvId.value = conversationId
      } else {
        chatStore.adoptSession(
          conversationId,
          pendingConversationTitle,
          currentType.value,
        )
      }
    }

    if (result.needsHistoryReload && conversationId != null) {
      await loadConversation(conversationId, restoreAgentKb)
    }
    return true
  } finally {
    recovering.value = false
    if (
      queuedRecoveryConversationId !== undefined &&
      !offline.value &&
      !loading.value &&
      !workspaceUnmounted
    ) {
      const queuedConversationId = queuedRecoveryConversationId
      queuedRecoveryConversationId = undefined
      void tryRecoverPendingGeneration(queuedConversationId)
    }
  }
}

function handleOnline() {
  offline.value = false
  ElMessage.success('网络已恢复')
  if (loading.value) {
    // 在线事件可能早于断流异常收尾；等活动请求释放后再尝试续接。
    recoverAfterStream.value = true
  } else {
    void tryRecoverPendingGeneration()
  }
}
function handleOffline() {
  offline.value = true
  ElMessage.warning('网络连接已断开，请检查网络设置')
}

/** 是否可发送：无历史加载中、有内容且无上传中的附件 */
const canSend = computed(() => {
  if (recovering.value) return false
  if (historyLoading.value) return false
  if (hasUploading.value) return false
  return input.value.trim().length > 0
})

watch(loading, (isLoading) => {
  if (isLoading || !recoverAfterStream.value) return
  recoverAfterStream.value = false
  if (!offline.value) void tryRecoverPendingGeneration()
})

/* ------------------------------------------------------------------ */
/*  会话切换监听                                                      */
/* ------------------------------------------------------------------ */
watch(
  () => chatStore.currentId,
  async (id) => {
    if (id == null) {
      dispose()
      messages.value = []
      attachments.value = []
      hasUploading.value = false
      input.value = ''
      return
    }
    // 新建会话：不加载历史（避免空数组覆盖 onSend 刚 push 的消息），消费掉标记
    if (chatStore.justCreated) {
      chatStore.justCreated = false
      return
    }
    // 切换到已有会话：清空当前消息并加载历史（Agent 会话同时恢复绑定）
    dispose()
    messages.value = []
    attachments.value = []
    hasUploading.value = false
    input.value = ''
    await loadConversation(id, restoreAgentKb)
    if (chatStore.currentId !== id) return
    await tryRecoverPendingGeneration(id)
  },
)

/* 知识库问答：知识库已绑定会话时恢复会话并加载历史
 * （kb 信息在 KnowledgeView 中异步加载，绑定 id 迟于挂载到达，故用 watch） */
watch(
  () => props.knowledgeConversationId,
  async (id) => {
    if (props.mode !== 'knowledge' || id == null) return
    if (knowledgeConvId.value === id) return
    dispose()
    knowledgeConvId.value = id
    await loadConversation(id)
    if (knowledgeConvId.value !== id) return
    await tryRecoverPendingGeneration(id)
  },
  { immediate: true },
)

/**
 * 非关键预取延迟到浏览器空闲时执行（TTFT 优化）。
 * Agent 知识库列表只用于绑定下拉，不参与首条消息发送；若在挂载时立即请求，
 * 会和首条消息的 fetch 争夺带宽与连接，拉高首字时间。
 */
let idleHandle: number | null = null
function runWhenIdle(task: () => void) {
  if (typeof requestIdleCallback === 'function') {
    idleHandle = requestIdleCallback(
      () => {
        idleHandle = null
        task()
      },
      { timeout: 2000 },
    )
  } else {
    // Safari 等不支持 requestIdleCallback 的环境退化为短延时
    idleHandle = window.setTimeout(() => {
      idleHandle = null
      task()
    }, 300)
  }
}

/** 卸载时取消尚未执行的空闲任务，避免组件销毁后仍发起请求 */
function cancelIdleTask() {
  if (idleHandle == null) return
  if (typeof cancelIdleCallback === 'function') cancelIdleCallback(idleHandle)
  else clearTimeout(idleHandle)
  idleHandle = null
}

/**
 * 页面挂载后：
 * 1. 如果 store 里有 pendingPrompt（从 workspace 跳转过来），消费它作为首条消息发送
 * 2. 否则如果已有 currentId（从 sidebar 直接点进会话），加载该会话的信息与历史消息
 */
onMounted(async () => {
  workspaceUnmounted = false
  // 全局网络状态监听：断网/恢复时更新警告条并 toast 提示
  window.addEventListener('online', handleOnline)
  window.addEventListener('offline', handleOffline)

  // Agent 模式：知识库列表属于绑定下拉的附属数据，延后到空闲时预取；
  // 若本次是“带问题直达发送”（pendingPrompt），直接跳过，优先保证首字带宽。
  if (
    props.mode === 'agent' &&
    !chatStore.pendingPrompt &&
    !kbStore.bases &&
    !kbStore.loading
  ) {
    runWhenIdle(() => kbStore.fetchAll())
  }

  // 刷新后优先续接未完成生成，避免清空消息后丢失后台正在产出的回答。
  if (await tryRecoverPendingGeneration(currentConversationId())) return
  if (workspaceUnmounted) return

  const pending = chatStore.pendingPrompt
  if (pending) {
    chatStore.pendingPrompt = null
    onSend(pending)
  } else if (chatStore.currentId != null) {
    loadConversation(chatStore.currentId, restoreAgentKb)
  }
})

onBeforeUnmount(() => {
  workspaceUnmounted = true
  window.removeEventListener('online', handleOnline)
  window.removeEventListener('offline', handleOffline)
  cancelIdleTask()
  dispose()
})

/* ------------------------------------------------------------------ */
/*  发送消息                                                          */
/* ------------------------------------------------------------------ */
async function onSend(text?: string) {
  const content = (text ?? input.value).trim()
  if (!content || loading.value || recovering.value) return

  // 历史消息加载中：此时发送会与历史覆盖形成竞态，直接拦截
  if (historyLoading.value) {
    ElMessage.warning('正在加载会话历史，请稍候...')
    return
  }

  // 断网预检：提前拦截，不发注定失败的请求
  if (offline.value) {
    ElMessage.error('网络连接已断开，请检查网络后重试')
    return
  }

  // 有附件仍在上传中，阻止发送
  if (hasUploading.value) {
    ElMessage.warning('文件上传中，请稍候...')
    return
  }

  // 会话 id：
  // - knowledge：后端在首次提问时自动创建 knowledge 会话；
  // - chat / agent：首条消息也交给后端一体化接口创建，前端不再先 await
  //   createSession，从而省掉“先建会话再发消息”的一次 RTT（TTFT 优化）。
  const conversationId =
    props.mode === 'knowledge' ? knowledgeConvId.value : chatStore.currentId
  // 记录标题，等 start/agent_start 回传新会话 id 后补进侧栏列表
  pendingConversationTitle = content.slice(0, 30)

  // 收集已上传文件的 file_id
  const fileIds = attachments.value.flatMap((a) =>
    (a.status === 'done' && a.file_id ? [a.file_id] : []),
  )

  // 用户消息（含附件预览）
  const userAttachments: MessageAttachment[] = attachments.value
    .filter((a) => a.status === 'done')
    .map((a) => ({ id: a.uid, name: a.name, size: a.size }))

  messages.value.push({
    id: uid(),
    role: 'user',
    content,
    time: now(),
    attachments: userAttachments.length ? userAttachments : undefined,
  })
  trackEvent('message_send', {
    mode: props.mode,
    conversation_id: conversationId,
    is_new_conversation: conversationId == null,
    content_length: content.length,
    attachment_count: fileIds.length,
  })
  input.value = ''
  attachments.value = []
  hasUploading.value = false
  scrollToBottom()

  await runReply(conversationId, content, fileIds)
}

function onSuggestion(item: Suggestion) {
  if (loading.value) return
  onSend(item.title)
}

/* ------------------------------------------------------------------ */
/*  重新生成 / 复制                                                   */
/* ------------------------------------------------------------------ */
async function onRegenerate(m: ChatMessage) {
  if (loading.value) return
  const idx = messages.value.findIndex((x) => x.id === m.id)
  let userText = ''
  const fileIds: number[] = []
  for (let i = idx - 1; i >= 0; i--) {
    if (messages.value[i].role === 'user') {
      userText = messages.value[i].content
      break
    }
  }
  if (!userText) return
  const conversationId = props.mode === 'knowledge' ? knowledgeConvId.value : chatStore.currentId
  // 知识库问答首次提问尚未拿到会话 id 时允许重发（后端会创建会话）
  if (conversationId == null && props.mode !== 'knowledge') return

  messages.value.splice(idx)
  await runReply(conversationId, userText, fileIds)
}

async function onCopy(m: ChatMessage) {
  if (!m.content) return
  try {
    await navigator.clipboard.writeText(m.content)
    ElMessage.success('已复制')
  } catch {
    ElMessage.error('复制失败')
  }
}
</script>

<style scoped>
/* 整体容器：chat 路由下 .app-stage 无 padding（router meta.flush），height:100% 正好填满视口 */
.chat-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
  position: relative;
  background: var(--aws-background);
}

/* 主体滚动区 */
.chat-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

/* 输入框下方幽灵文字按钮行 */
.input-actions-row {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 8px;
  padding-left: 8px;
}
/* 动作项：按钮 + 弹出层的定位锚点（弹出层相对各自按钮定位） */
.action-item {
  position: relative;
  display: flex;
}

/* 输入框内部：已选工具高亮文字（加粗 + x 移除） */
.tool-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  align-self: flex-end;
  margin-bottom: 8px;
  padding-right: 2px;
  max-width: 55%;
}
.tool-tag {
  display: inline-flex;
  align-items: center;
  white-space: nowrap;
}
.tool-tag-name {
  color: var(--aws-primary);
  font-weight: var(--aws-weight-medium, 600);
  font-size: var(--aws-text-sm);
}
.tool-tag-x {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  padding: 0;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: var(--aws-primary);
  opacity: 0.6;
  cursor: pointer;
  transition: opacity 0.15s, background-color 0.15s;
}
.tool-tag-x:hover {
  opacity: 1;
  background: color-mix(in srgb, var(--aws-primary) 12%, transparent);
}
.ghost-btn {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 6px 10px;
  border-radius: var(--aws-radius-md);
  color: var(--aws-muted);
  background: transparent;
  border: none;
  font-size: var(--aws-text-xs);
  transition: color 0.15s, background-color 0.15s;
}
.ghost-btn:hover:not(:disabled) {
  color: var(--aws-primary);
  background: color-mix(in srgb, var(--aws-primary) 6%, transparent);
}
.ghost-btn.ghost-active {
  color: var(--aws-primary);
  background: color-mix(in srgb, var(--aws-primary) 8%, transparent);
}
.ghost-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

/* 工具弹出层 */
.tool-popover {
  position: absolute;
  bottom: calc(100% + 4px);
  left: 0;
  width: 280px;
  background: var(--aws-card);
  border: 1px solid var(--aws-border);
  border-radius: var(--aws-radius-lg);
  box-shadow: 0 10px 30px rgba(15, 23, 42, 0.12);
  z-index: 50;
  overflow: hidden;
  padding: 8px;
}
.tool-popover-title {
  font-size: var(--aws-text-xs);
  font-weight: var(--aws-weight-medium);
  color: var(--aws-muted);
  padding: 4px 8px 8px;
}
.tool-option {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px;
  border-radius: var(--aws-radius-sm);
  cursor: pointer;
  transition: background-color 0.15s;
  font-size: var(--aws-text-sm);
}
.tool-option:hover {
  background: var(--aws-sidebar-active);
}
.tool-option input[type="checkbox"] {
  accent-color: var(--aws-primary);
}
.tool-option-name {
  font-weight: var(--aws-weight-medium);
  color: var(--aws-foreground);
}
.tool-option-desc {
  color: var(--aws-muted);
  font-size: var(--aws-text-xs);
  margin-left: auto;
}

/* 知识库选择下拉：选项为按钮（点击已选可取消绑定） */
.kb-popover {
  width: 320px;
}
.kb-option {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px;
  border: none;
  border-radius: var(--aws-radius-sm);
  background: transparent;
  cursor: pointer;
  text-align: left;
  font-size: var(--aws-text-sm);
  transition: background-color 0.15s;
}
.kb-option:hover {
  background: var(--aws-sidebar-active);
}
.kb-option.is-selected {
  color: var(--aws-primary);
}
.kb-option.is-selected .tool-option-name {
  color: var(--aws-primary);
}
.kb-empty {
  padding: 12px 8px;
  color: var(--aws-muted);
  font-size: var(--aws-text-xs);
}
.kb-popover-tip {
  margin-top: 4px;
  padding: 6px 8px 2px;
  border-top: 1px solid var(--aws-divider);
  color: var(--aws-muted);
  font-size: var(--aws-text-xs);
}

/* 弹出层 backdrop */
.popover-backdrop {
  position: fixed;
  inset: 0;
  z-index: 40;
}

/* 下拉动画 */
.dropdown-enter-active,
.dropdown-leave-active {
  transition: opacity 0.15s, transform 0.15s;
}
.dropdown-enter-from,
.dropdown-leave-to {
  opacity: 0;
  transform: translateY(6px);
}
</style>
