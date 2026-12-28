import type { QuestionTreeWorkspaceProps } from "@/app/types";
import { ManualQuestionModal } from "./ManualQuestionModal";
import { QuestionTreeView } from "./QuestionTreeView";

export function QuestionTreeWorkspace(props: QuestionTreeWorkspaceProps) {
  return (
    <>
      <QuestionTreeView {...props} />
      <ManualQuestionModal
        data={props.data}
        stillMotion={props.stillMotion}
        manualParentRef={props.manualParentRef}
        selectedNodeRef={props.selectedNodeRef}
        onOpenManualCreation={props.onOpenManualCreation}
        onToast={props.onToast}
      />
    </>
  );
}
