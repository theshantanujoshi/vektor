import { practiceErrorMessage, type usePracticeAction } from "../api/practice";

export function PracticeError({ error, message, retry }: {
  error: Error;
  message: string;
  retry?: () => void;
}) {
  return (
    <div className="vk-alert vk-alert-danger flex-wrap items-center justify-between gap-2">
      <span role="alert">{practiceErrorMessage(error, message)}</span>
      {retry && (
        <button type="button" onClick={retry} className="vk-btn vk-btn-secondary vk-btn-sm">Try again</button>
      )}
    </div>
  );
}

export function PracticeActionStatus({ action }: { action: ReturnType<typeof usePracticeAction> }) {
  return (
    <>
      <p role="status" className="text-xs text-[var(--text-secondary)]">
        {action.isPending ? "Saving…" : action.data}
      </p>
      {action.error && <PracticeError error={action.error} message="The change could not be saved. Try again." />}
    </>
  );
}

export function PracticeLoading({ label }: { label: string }) {
  return <div role="status" className="vk-skeleton px-3 py-3 text-xs text-[var(--text-secondary)]">{label}</div>;
}
