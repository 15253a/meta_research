import { Component, type ErrorInfo, type ReactNode } from "react";

type Props = { name: string; children: ReactNode };
type State = { error: Error | null };

export class PanelErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`Panel "${this.props.name}" render failed:`, error, info);
  }

  render(): ReactNode {
    if (!this.state.error) return this.props.children;
    return (
      <section className="panel-error-boundary" role="alert">
        <b>{this.props.name}暂时无法显示</b>
        <p>{this.state.error.message || "渲染出现异常，请点击重试。"}</p>
        <button type="button" onClick={() => this.setState({ error: null })}>
          重试显示
        </button>
      </section>
    );
  }
}
