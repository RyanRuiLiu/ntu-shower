import { useToastStore } from '@/stores/toast'
import { COPY } from '@/shared/copy'

/** 复制到剪贴板并给出统一反馈：失败是用户可见的结果，不是异常。 */
export async function copyText(text: string): Promise<void> {
  const toast = useToastStore()
  try {
    await navigator.clipboard.writeText(text)
    toast.show(COPY.copied, 'success')
  } catch {
    toast.show(COPY.copyFailed, 'error')
  }
}
