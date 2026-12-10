import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { detectInitialLocale } from "../i18n/I18nContext";
import { en } from "../i18n/en";
import { ja } from "../i18n/ja";
import { ko } from "../i18n/ko";

interface ErrorBoundaryProps {
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
  componentStack: string;
}

export class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  public state: ErrorBoundaryState = {
    hasError: false,
    errorMessage: "",
    componentStack: "",
  };

  public static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error.message || "Unexpected rendering error",
      componentStack: "",
    };
  }

  public componentDidCatch(error: Error, info: ErrorInfo): void {
    this.setState({
      errorMessage: error.stack || error.message || "Unexpected rendering error",
      componentStack: info.componentStack || "",
    });
  }

  private handleReset = (): void => {
    this.setState({
      hasError: false,
      errorMessage: "",
      componentStack: "",
    });
  };

  public render(): ReactNode {
    if (this.state.hasError) {
      const locale = detectInitialLocale();
      const copy =
        locale === "ko"
          ? ko.errorBoundary
          : locale === "ja"
            ? ja.errorBoundary
            : en.errorBoundary;

      return (
        <div className="error-boundary-shell">
          <div className="error-boundary-card" role="alert">
            <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <AlertTriangle size={18} strokeWidth={1.5} color="#b91c1c" />
              <h1 className="section-title">{copy.title}</h1>
            </div>
            <p className="dropzone-hint" style={{ textAlign: "left" }}>
              {copy.subtitle}
            </p>
            <details className="error-details">
              <summary>{copy.detailsLabel}</summary>
              <pre className="stderr-pre">
                {this.state.errorMessage}
                {this.state.componentStack}
              </pre>
            </details>
            <div style={{ display: "flex", gap: "8px" }}>
              <button
                type="button"
                className="btn btn--primary"
                onClick={this.handleReset}
              >
                <RotateCcw size={14} strokeWidth={1.5} />
                {copy.recover}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => window.location.reload()}
              >
                {copy.reload}
              </button>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
