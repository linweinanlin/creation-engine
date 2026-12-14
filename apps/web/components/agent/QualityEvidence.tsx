import { AlertTriangle, CheckCircle2, CircleX, History, ShieldCheck } from "lucide-react";
import { QUALITY_DEFECT_LABELS, STATUS_LABELS, type AgentGeneration } from "@creation-engine/contracts";

const preservationLabels = {
  PRODUCT_STRUCTURE: QUALITY_DEFECT_LABELS.PRODUCT_STRUCTURE,
  TEXT_LOGO: QUALITY_DEFECT_LABELS.TEXT_LOGO,
  COLOR_MATERIAL: QUALITY_DEFECT_LABELS.COLOR_MATERIAL,
  UNREQUESTED_CHANGE: "未要求改动",
} as const;

export function QualityEvidence({ generation }: { generation: AgentGeneration }) {
  const brief = generation.requestBrief;
  const review = generation.qualityReview;
  if (!brief || !review) return null;
  const checks = new Map(review.requirementChecks.map((item) => [item.requirementId, item]));

  return <section className="quality-evidence" aria-label="自动质检证据">
    <div className="quality-score">
      <strong>质检分数 {review.score ?? "无法计分"}</strong>
      <span>{review.verdict === "PASSED" ? "全部要求已完成" : "存在未通过项"}</span>
    </div>

    {brief.requiredChanges.length ? <div className="quality-section">
      <h3>要求完成度</h3>
      <ul>{brief.requiredChanges.map((requirement) => {
        const check = checks.get(requirement.id);
        const passed = check?.status === "PASS";
        return <li className={passed ? "pass" : "fail"} key={requirement.id}>
          {passed ? <CheckCircle2 size={16} /> : <CircleX size={16} />}
          <div><strong>{requirement.label}</strong><span>{check ? STATUS_LABELS.requirements[check.status] : "缺少检查"}</span>
            <p>{check?.evidence ?? "未返回可验证证据"}</p></div>
        </li>;
      })}</ul>
    </div> : null}

    {review.preservationChecks.length ? <div className="quality-section">
      <h3><ShieldCheck size={15} />商品保持</h3>
      <ul>{review.preservationChecks.map((check) => <li className={check.status === "PASS" ? "pass" : "fail"} key={check.code}>
        {check.status === "PASS" ? <CheckCircle2 size={16} /> : <CircleX size={16} />}
        <div><strong>{preservationLabels[check.code]}</strong><span>{STATUS_LABELS.preservation[check.status]}</span><p>{check.evidence}</p></div>
      </li>)}</ul>
    </div> : null}

    {review.defects.length ? <div className="quality-section defects">
      <h3><AlertTriangle size={15} />可见缺陷</h3>
      <ul>{review.defects.map((defect, index) => <li className="fail" key={`${defect.code}-${index}`}>
        <AlertTriangle size={16} /><div><strong>{QUALITY_DEFECT_LABELS[defect.code]} · {STATUS_LABELS.severity[defect.severity]}</strong><span>{defect.region}</span><p>{defect.evidence}</p><small><b>修复建议：</b><span>{defect.repairInstruction}</span></small></div>
      </li>)}</ul>
    </div> : null}

    {generation.qualityReviews.length ? <div className="quality-timeline">
      <h3><History size={15} />尝试记录</h3>
      {generation.qualityReviews.map((item, index) => <p key={item.id}>
        第 {item.attemptNumber ?? index + 1} 次 · {STATUS_LABELS.quality[item.verdict]}{item.score === null ? "" : ` · ${item.score} 分`}
      </p>)}
    </div> : null}
  </section>;
}
