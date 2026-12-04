// Pure and client-safe: no server imports.
export type BridgeConnection = 'not-configured' | 'configured' | 'verified';
export type BridgeWriteFlow =
  | 'not-connected'
  | 'not-configured'
  | 'partial-config'
  | 'disabled-in-demo'
  | 'config-error'
  | 'configured-not-runtime-verified';
export type BridgeStatus = {
  connection: BridgeConnection;
  writeFlow: BridgeWriteFlow;
  verifiedAt: string | null;
  configError?: boolean;
};

export function bridgeStatus(input: {
  configured: boolean;
  verifiedAt: string | null;
  writeFlow?: BridgeWriteFlow;
  configError?: boolean;
}): BridgeStatus {
  const connection: BridgeConnection = !input.configured || input.configError
    ? 'not-configured'
    : input.verifiedAt
      ? 'verified'
      : 'configured';
  const writeFlow: BridgeWriteFlow = input.writeFlow ?? 'not-connected';
  return {
    connection,
    writeFlow,
    verifiedAt: connection === 'verified' ? input.verifiedAt : null,
    ...(input.configError ? { configError: true } : {}),
  };
}

export function bridgeLabels(s: BridgeStatus): string[] {
  const labels: string[] = [
    s.configError
      ? 'lỗi cấu hình'
      : s.connection === 'not-configured'
        ? 'chưa cấu hình'
        : 'đã cấu hình',
  ];
  if (s.connection === 'verified') labels.push('đã kiểm thực tế');
  switch (s.writeFlow) {
    case 'configured-not-runtime-verified':
      labels.push('luồng ghi đã cấu hình (chưa xác minh runtime)');
      break;
    case 'partial-config':
      labels.push('luồng ghi cấu hình chưa đủ');
      break;
    case 'disabled-in-demo':
      labels.push('luồng ghi tắt ở bản mô phỏng');
      break;
    case 'config-error':
      labels.push('lỗi cấu hình luồng ghi');
      break;
    case 'not-configured':
      labels.push('chưa cấu hình luồng ghi');
      break;
    default:
      labels.push('chưa nối luồng ghi');
      break;
  }
  return labels;
}

// Slice 1: no verification source exists (OQ-23 (a) decided: bridge verification stays off in this slice). Configuration never counts as verification.
export async function bridgeVerifiedAt(): Promise<string | null> {
  return null;
}
