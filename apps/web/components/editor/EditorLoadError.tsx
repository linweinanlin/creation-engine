import Link from "next/link";

export function EditorLoadError() {
  return (
    <main className="editor-load-error">
      <div>
        <p>生成结果不可用</p>
        <h1>无法打开这张生成图</h1>
        <span>可编辑质检通过或人工采用的成图；未采用的套图可以打开草稿。也请确认任务仍存在且本地服务已启动。</span>
        <Link href="/">返回智能体</Link>
      </div>
    </main>
  );
}
