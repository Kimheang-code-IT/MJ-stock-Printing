<script setup lang="ts">
import { useFinanceRepository } from '~/repositories/index'
import { apiErrorMessage, isApiErrorHandled } from '~/utils/api/errors'

const open = defineModel<boolean>('open', { default: false })
const props = defineProps<{ period: Record<string, unknown> | null, action: 'close' | 'reopen' }>()
const emit = defineEmits<{ saved: [] }>()
const { t } = useI18n()
const finance = useFinanceRepository()
const auth = useAuthStore()
const toast = useToast()
const busy = ref(false)
const reason = ref('')
watch(open, (value) => { if (value) reason.value = '' })

async function submit() {
  const id = String(props.period?.id || '')
  if (!id || busy.value || !auth.canAccessPage('settings.update')) return
  if (props.action === 'reopen' && !reason.value.trim()) return
  busy.value = true
  try {
    if (props.action === 'close') await finance.closeAccountingPeriod(id)
    else await finance.reopenAccountingPeriod(id, reason.value.trim())
    toast.add({ title: t(props.action === 'close' ? 'app.finance.closed' : 'app.finance.reopened'), color: 'success' })
    open.value = false
    emit('saved')
  }
  catch (error) {
    if (!isApiErrorHandled(error)) toast.add({ title: t('app.finance.toggleFailed'), description: apiErrorMessage(error, t('app.finance.toggleFailed')), color: 'error' })
  }
  finally { busy.value = false }
}
</script>

<template>
  <CommonAppDialog
    v-model:open="open"
    :title="t(action === 'close' ? 'app.finance.close' : 'app.finance.reopen')"
    icon="i-lucide-calendar-range"
    size="sm"
    :loading="busy"
  >
    <div class="space-y-3">
      <p class="font-medium">{{ period?.periodName }}</p>
      <p class="text-sm text-muted">{{ period?.startDate }} → {{ period?.endDate }}</p>
      <p class="text-sm text-muted">{{ t(action === 'close' ? 'app.finance.closeHint' : 'app.finance.reopenHint') }}</p>
      <CommonAppTextareaField
        v-if="action === 'reopen'"
        v-model="reason"
        :label="t('app.finance.reopenReason')"
        :rows="3"
        :required="true"
      />
    </div>
    <template #footer>
      <div class="flex w-full justify-end gap-2">
        <UButton
          color="neutral"
          variant="ghost"
          :label="t('common.cancel')"
          :disabled="busy"
          @click="open = false"
        />
        <UButton
          :label="t(action === 'close' ? 'app.finance.close' : 'app.finance.reopen')"
          :loading="busy"
          :disabled="busy || (action === 'reopen' && !reason.trim())"
          @click="submit"
        />
      </div>
    </template>
  </CommonAppDialog>
</template>
