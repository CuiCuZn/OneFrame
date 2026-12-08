import { useEffect, useState } from "react";
import { Check, Clipboard, Plug } from "lucide-react";
import { api } from "../lib/api";
import { useCopy } from "../lib/hooks";
import type { McpInfo } from "../lib/types";
import { Badge, Button } from "./ui";

export default function McpGatewayCard() {
  const [info, setInfo] = useState<McpInfo | null>(null);
  const { copied, copy } = useCopy();

  useEffect(() => {
    api.mcp
      .info()
      .then(setInfo)
      .catch(() => setInfo(null));
  }, []);

  if (!info) return null;

  const configSnippet = JSON.stringify(info.client_config, null, 2);

  return (
    <section className="panel">
      <div className="panel-head">
        <span className="panel-title">
          <Plug size={15} /> Agent / MCP 网关
        </span>
        <Badge tone="ok" dot>
          MCP {info.protocol_version}
        </Badge>
      </div>
      <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <p className="hint-block" style={{ margin: 0 }}>
          外部 AI Agent（如 Antigravity、Claude Desktop、Cursor）可通过标准 MCP JSON-RPC 2.0 HTTP 协议直接查询参考库、导入剧本分镜或调用本地模型生成。
        </p>
        <div className="setting-row" style={{ padding: "4px 0" }}>
          <div>
            <strong>MCP HTTP 端点</strong>
            <em>{info.tools.length} 个标准工具可用；若已开启访问保护，请在客户端携带 Bearer Token</em>
          </div>
          <Button
            size="sm"
            variant="soft"
            icon={copied ? <Check size={13} /> : <Clipboard size={13} />}
            onClick={() => void copy(configSnippet)}
          >
            {copied ? "已复制配置" : "复制客户端 JSON"}
          </Button>
        </div>
        <div className="code-block" style={{ whiteSpace: "pre" }}>
          {configSnippet}
        </div>
      </div>
    </section>
  );
}
