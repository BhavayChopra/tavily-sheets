import { Source } from "./components/Tooltip";

export type GlassStyle = {
  base: string;
  card: string;
  input: string;
};

export type CellData = {
  value: string;
  sources?: Source[];
  enriched?: boolean;
  loading?: boolean;
  taskId?: string;
};

export type HeaderType = "target" | "extra";

export type EnrichmentField = {
  value: string;
  sources?: string[];
};

export type BatchRowResult = {
  row_index?: number;
  fields: Record<string, EnrichmentField>;
};

export type EnrichmentRowResult = {
  name: string;
  row_index?: number;
  fields: Record<string, EnrichmentField>;
  missing_fields?: string[];
};

export type BatchStatusResult = {
  rows: EnrichmentRowResult[];
};

export type RowEnrichmentPayload = {
  context: Record<string, string>;
  target_fields: string[];
};

export type BatchStatusResponse = {
  status: string;
  result?: BatchStatusResult;
};

export type SpreadsheetData = {
  headers: string[];
  rows: CellData[][];
  headerTypes?: HeaderType[];
  fieldKeys?: (string | null)[];
};

export type Position = {
  row: number;
  col: number;
};
