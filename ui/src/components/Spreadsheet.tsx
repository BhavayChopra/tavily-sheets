import React, {
  useState,
  useRef,
  useEffect,
  SetStateAction,
  Dispatch,
} from "react";
import {
  SpreadsheetData,
  Position,
  BatchStatusResponse,
  EnrichmentRowResult,
  HeaderType,
} from "../types";
import { Sparkles, Trash2, Pencil, Plus } from "lucide-react";
import { motion } from "framer-motion";
import { ToastDetail } from "../App";
import SourcesTooltip from "./Tooltip";

const NOT_FOUND = "Information not found";

interface SpreadsheetProps {
  data: SpreadsheetData;
  setData: Dispatch<SetStateAction<SpreadsheetData>>;
  setToast: Dispatch<SetStateAction<ToastDetail>>;
  apiUrl: string;
}

const Spreadsheet: React.FC<SpreadsheetProps> = ({
  setToast,
  data,
  setData,
  apiUrl,
}) => {
  const [activeCell, setActiveCell] = useState<Position | null>(null);
  const [editValue, setEditValue] = useState("");
  const [isEditing, setIsEditing] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const [tooltipOpenCell, setTooltipOpenCell] = useState<{
    row: number;
    col: number;
  } | null>(null);

  const normalizeFieldKey = (header: string) =>
    header.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");

  const getFieldKey = (dataset: SpreadsheetData, index: number): string | null => {
    if (dataset.fieldKeys && index < dataset.fieldKeys.length) {
      const key = dataset.fieldKeys[index];
      if (key === null || key === undefined) {
        return null;
      }
      return key;
    }

    if (dataset.headerTypes && dataset.headerTypes[index] === "extra") {
      return null;
    }

    const header = dataset.headers[index];
    if (!header) {
      return null;
    }

    const normalized = normalizeFieldKey(header);
    return normalized || null;
  };

  const isTargetColumn = (dataset: SpreadsheetData, index: number): boolean => {
    if (dataset.headerTypes) {
      return dataset.headerTypes[index] === "target";
    }
    const key = getFieldKey(dataset, index);
    return !!key;
  };

  const buildRowContext = (dataset: SpreadsheetData, row: typeof data.rows[number]) => {
    const structuredFields: Record<string, string> = {};
    const extraColumns: Record<string, string> = {};

    dataset.headers.forEach((header, index) => {
      const cellValue = row[index]?.value ?? "";
      if (!cellValue) {
        return;
      }

      const fieldKey = getFieldKey(dataset, index);
      if (fieldKey) {
        structuredFields[fieldKey] = cellValue;
      } else {
        extraColumns[header] = cellValue;
      }
    });

    if (!structuredFields.name) {
      structuredFields.name = row[0]?.value ?? "";
    }

    return { structuredFields, extraColumns };
  };

  const sanitizeRecord = (record: Record<string, string | undefined | null>) => {
    return Object.entries(record).reduce<Record<string, string>>((acc, [key, value]) => {
      const trimmed = (value ?? "").trim();
      if (trimmed) {
        acc[key] = trimmed;
      }
      return acc;
    }, {});
  };

  const buildApiContextPayload = (
    structuredFields: Record<string, string>,
    extraColumns: Record<string, string>,
    fallbackName: string,
  ) => {
    const baseFields = new Set(["name", "hospital_name", "address", "phone"]);
    const sanitizedStructured = sanitizeRecord(structuredFields);
    const sanitizedExtras = sanitizeRecord(extraColumns);

    const name = sanitizedStructured.name || fallbackName;
    const hospitalName = sanitizedStructured.hospital_name || "";
    const address = sanitizedStructured.address || "";
    const phone = sanitizedStructured.phone || "";

    const extras: Record<string, string> = {};
    Object.entries(sanitizedStructured).forEach(([key, value]) => {
      if (!baseFields.has(key)) {
        extras[key] = value;
      }
    });

    return {
      name,
      hospital_name: hospitalName,
      address,
      phone,
      extras,
      extra_columns: sanitizedExtras,
    };
  };

  const applyRowResults = (rowIndex: number, rowResult?: EnrichmentRowResult) => {
    setData((prevData) => {
      const updatedRows = [...prevData.rows];
      const currentRow = [...updatedRows[rowIndex]];

      prevData.headers.forEach((_, colIndex) => {
        const fieldKey = getFieldKey(prevData, colIndex);
        if (!fieldKey || fieldKey === "name") {
          currentRow[colIndex] = { ...currentRow[colIndex], loading: false };
          return;
        }

        const fieldData = rowResult?.fields?.[fieldKey];
        if (fieldData) {
          const displayValue = fieldData.value ?? "";
          const isNotFound = displayValue === NOT_FOUND;
          const sources = (fieldData.sources || []).map((url) => ({ title: url, url }));

          currentRow[colIndex] = {
            value: displayValue,
            enriched: !!displayValue && !isNotFound,
            loading: false,
            sources: isNotFound ? [] : sources,
          };
        } else {
          currentRow[colIndex] = { ...currentRow[colIndex], loading: false };
        }
      });

      updatedRows[rowIndex] = currentRow;
      return { ...prevData, rows: updatedRows };
    });
  };

  // Add a new row
  const addRow = () => {
    const newRows = [...data.rows];
    newRows.push(Array(data.headers.length).fill({ value: "" }));
    setData({ ...data, rows: newRows });
  };

  // Add a new column
  const addColumn = () => {
    const newHeaders = [...data.headers, "New Column"];
    const newHeaderTypes = data.headerTypes
      ? ([...data.headerTypes, "extra"] as HeaderType[])
      : undefined;
    const newFieldKeys = data.fieldKeys ? [...data.fieldKeys, null] : undefined;
    const newRows = data.rows.map((row) => [...row, { value: "" }]);
    setData({
      ...data,
      headers: newHeaders,
      headerTypes: newHeaderTypes,
      fieldKeys: newFieldKeys,
      rows: newRows,
    });
  };

  const deleteColumn = (colIndex: number) => {
    if (colIndex === 0) return;

    const newHeaders = data.headers.filter((_, index) => index !== colIndex);
    const newHeaderTypes = data.headerTypes?.filter((_, index) => index !== colIndex);
    const newFieldKeys = data.fieldKeys?.filter((_, index) => index !== colIndex);
    const newRows = data.rows.map((row) => row.filter((_, index) => index !== colIndex));

    setData({
      ...data,
      headers: newHeaders,
      headerTypes: newHeaderTypes,
      fieldKeys: newFieldKeys,
      rows: newRows,
    });
  };

  // Focus on cell
  const focusCell = (row: number, col: number) => {
    if (tooltipOpenCell?.row === row && tooltipOpenCell?.col === col) {
      return;
    }

    const nextValue = data.rows[row]?.[col]?.value ?? "";
    setActiveCell({ row, col });
    setEditValue(nextValue);
    setIsEditing(false);
  };

  const enterEditMode = (row: number, col: number, initialValue?: string) => {
    const cell = data.rows[row]?.[col];
    if (!cell || cell.loading) {
      return;
    }
    setActiveCell({ row, col });
    setIsEditing(true);
    setEditValue(initialValue !== undefined ? initialValue : cell.value ?? "");
    setTimeout(() => inputRef.current?.focus(), 0);
  };

  // Handle cell change
  const handleCellChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setEditValue(e.target.value);
  };

  // Save cell value
  const saveCell = () => {
    if (activeCell) {
      const { row, col } = activeCell;
      const newRows = [...data.rows];
      newRows[row][col] = {
        ...newRows[row][col],
        value: editValue,
        sources: [],
      };
      setData({ ...data, rows: newRows });
      setIsEditing(false);
      setActiveCell({ row, col });
    }
  };

  // Handle key events
  const handleKeyDown = (
    e: React.KeyboardEvent<HTMLTableCellElement | HTMLInputElement>,
  ) => {
    if (isEditing) {
      if (e.key === "Enter") {
        e.preventDefault();
        saveCell();
      } else if (e.key === "Escape") {
        e.preventDefault();
        setIsEditing(false);
        setEditValue("");
      }
      return;
    }

    if (!activeCell) {
      return;
    }

    const { row, col } = activeCell;

    switch (e.key) {
      case "Enter": {
        e.preventDefault();
        enterEditMode(row, col);
        break;
      }
      case "Escape": {
        e.preventDefault();
        setActiveCell(null);
        setIsEditing(false);
        setEditValue("");
        break;
      }
      case "ArrowUp":
      case "ArrowDown":
      case "ArrowLeft":
      case "ArrowRight": {
        e.preventDefault();
        const rowDelta = e.key === "ArrowUp" ? -1 : e.key === "ArrowDown" ? 1 : 0;
        const colDelta = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;

        setActiveCell((prev) => {
          const base = prev ?? { row: 0, col: 0 };
          const rowCount = data.rows.length;
          const colCount = data.headers.length;
          const nextRow = Math.min(Math.max(base.row + rowDelta, 0), rowCount - 1);
          const nextCol = Math.min(Math.max(base.col + colDelta, 0), colCount - 1);
          setEditValue(data.rows[nextRow]?.[nextCol]?.value ?? "");
          return { row: nextRow, col: nextCol };
        });
        break;
      }
      case "Tab": {
        e.preventDefault();
        const colDelta = e.shiftKey ? -1 : 1;
        setActiveCell((prev) => {
          const base = prev ?? { row: 0, col: 0 };
          const rowCount = data.rows.length;
          const colCount = data.headers.length;
          let nextRow = base.row;
          let nextCol = base.col + colDelta;

          if (nextCol < 0) {
            nextCol = colCount - 1;
            nextRow = Math.max(base.row - 1, 0);
          } else if (nextCol >= colCount) {
            nextCol = 0;
            nextRow = Math.min(base.row + 1, rowCount - 1);
          }

          setEditValue(data.rows[nextRow]?.[nextCol]?.value ?? "");
          return { row: nextRow, col: nextCol };
        });
        break;
      }
      case "Backspace":
      case "Delete": {
        e.preventDefault();
        enterEditMode(row, col, "");
        break;
      }
      default: {
        if (e.key.length === 1 && !e.metaKey && !e.ctrlKey && !e.altKey) {
          e.preventDefault();
          enterEditMode(row, col, e.key);
        }
      }
    }
  };

  // Row enrichment function - enriches multiple fields for a single person
  const pollTaskStatus = async (taskId: string): Promise<BatchStatusResponse> => {
    const response = await fetch(`${apiUrl}/api/enrich-medical/batch/${taskId}`);
    if (!response.ok) {
      throw new Error(`Polling error ${response.status}`);
    }
    return (await response.json()) as BatchStatusResponse;
  };

  const pollUntilComplete = async (
    taskId: string,
    rowIndex: number,
    onProgress?: (rowResult: EnrichmentRowResult) => void,
  ): Promise<EnrichmentRowResult | undefined> => {
    let status: BatchStatusResponse;
    let matchedRow: EnrichmentRowResult | undefined;

    do {
      status = await pollTaskStatus(taskId);
      status.result?.rows?.forEach((rowResult) => {
        if (typeof rowResult.row_index === "number") {
          applyRowResults(rowResult.row_index, rowResult);
          if (rowResult.row_index === rowIndex) {
            matchedRow = rowResult;
            onProgress?.(rowResult);
          }
        }
      });
      if (status.status !== "completed") {
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    } while (status.status !== "completed");

    return matchedRow;
  };

  const enrichRow = async (rowIndex: number) => {
    const row = data.rows[rowIndex];
    if (!row[0].value?.length) {
      setToast({
        message: "Please specify a name in the first column",
        type: "error",
        isShowing: true,
      });
      return;
    }

    // Set all enrichable cells in the row to loading state
    const newRows = [...data.rows];
    const newRow = [...row];
    
    // Only set loading for empty cells that will be enriched
    data.headers.forEach((_, colIndex) => {
      if (colIndex > 0 && isTargetColumn(data, colIndex)) {
        const cellValue = row[colIndex]?.value?.trim();
        if (!cellValue) {
          newRow[colIndex] = { ...newRow[colIndex], loading: true };
        }
      }
    });
    newRows[rowIndex] = newRow;
    setData({ ...data, rows: newRows });

    try {
      // Prepare context from existing row data
    const fieldsToEnrich = data.headers
      .map((_, colIndex) => {
        const fieldKey = getFieldKey(data, colIndex);
        if (colIndex === 0 || !fieldKey) {
          return null;
        }
        const cellValue = row[colIndex]?.value?.trim();
        if (cellValue) {
          return null;
        }
        return fieldKey;
      })
      .filter((fieldKey): fieldKey is string => Boolean(fieldKey));

      // Check if there are any fields to enrich
      if (fieldsToEnrich.length === 0) {
        setToast({
          message: `No empty fields to enrich for ${row[0].value}`,
          type: "info",
          isShowing: true,
        });
        // Remove loading state (only from cells that were set to loading)
        const noEnrichRows = [...data.rows];
        const noEnrichRow = [...row];
        data.headers.forEach((header, colIndex) => {
          if (colIndex > 0 && header.trim() !== "") {
            const cellValue = row[colIndex]?.value?.trim();
            if (!cellValue || cellValue === "") {
              noEnrichRow[colIndex] = { ...noEnrichRow[colIndex], loading: false };
            }
          }
        });
        noEnrichRows[rowIndex] = noEnrichRow;
        setData({ ...data, rows: noEnrichRows });
        return;
      }

      console.log(`Enriching ${fieldsToEnrich.length} fields for ${row[0].value}:`, fieldsToEnrich);

      const { structuredFields, extraColumns } = buildRowContext(data, row);
      const contextPayload = buildApiContextPayload(
        structuredFields,
        extraColumns,
        row[0]?.value ?? "",
      );
      const payload = {
        rows: [
          {
            context: contextPayload,
            target_fields: fieldsToEnrich,
            row_index: rowIndex,
          },
        ],
      };

      const response = await fetch(`${apiUrl}/api/enrich-medical/batch`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}: ${response.statusText}`);
      }

      const { task_id } = await response.json();

      const finalRow = await pollUntilComplete(task_id, rowIndex);

      const enrichedCount = finalRow
        ? Object.values(finalRow.fields).filter(
            (field) => field.value && field.value !== NOT_FOUND,
          ).length
        : 0;

      setToast({
        message: `Enrichment complete for ${row[0].value}: ${enrichedCount}/${fieldsToEnrich.length}`,
        type: enrichedCount > 0 ? "success" : "info",
        isShowing: true,
      });
    } catch (error) {
      console.error('Row enrichment error:', error);
      
      // Remove loading state on error (only from cells that were set to loading)
      const errorRows = [...data.rows];
      const errorRow = [...row];
      data.headers.forEach((header, colIndex) => {
        if (colIndex > 0 && header.trim() !== "") {
          const cellValue = row[colIndex]?.value?.trim();
          if (!cellValue || cellValue === "") {
            errorRow[colIndex] = { ...errorRow[colIndex], loading: false };
          }
        }
      });
      errorRows[rowIndex] = errorRow;
      setData({ ...data, rows: errorRows });
      
      setToast({
        message: `Failed to enrich row: ${error instanceof Error ? error.message : 'Unknown error'}`,
        type: "error",
        isShowing: true,
      });
    }
  };

  // Agentic column enrichment using sequential row processing
  const enrichColumn = async (colIndex: number) => {
    const header = data.headers[colIndex];
    if (!header) {
      setToast({
        message: "Please set the column header",
        type: "error",
        isShowing: true,
      });
      return;
    }

    if (!isTargetColumn(data, colIndex)) {
      setToast({
        message: "This column is not mapped to an enrichable field",
        type: "error",
        isShowing: true,
      });
      return;
    }

    if (!data.rows.map((row) => row[0]).some((cell) => cell?.value?.length)) {
      setToast({
        message: "Please specify a key in the first column",
        type: "error",
        isShowing: true,
      });
      return;
    }

    // Get rows that need enrichment in this column
    const rowsToEnrich = data.rows
      .map((row, index) => ({ row, index }))
      .filter(({ row }) => {
        const hasName = row[0]?.value?.trim();
        const needsEnrichment = !row[colIndex]?.value?.trim() || row[colIndex].value === "";
        return hasName && needsEnrichment;
      });

    if (rowsToEnrich.length === 0) {
      setToast({
        message: "No cells need enrichment in this column",
        type: "info",
        isShowing: true,
      });
      return;
    }

    // Set loading state for cells that need enrichment
    const loadingRows = data.rows.map((row, rowIndex) => {
      const needsEnrichment = rowsToEnrich.some(({ index }) => index === rowIndex);
      if (needsEnrichment) {
        const newRow = [...row];
        newRow[colIndex] = { ...newRow[colIndex], loading: true };
        return newRow;
      }
      return row;
    });
    setData({ ...data, rows: loadingRows });

    try {
      let processedCount = 0;
      let successfulCount = 0;
      const fieldKey = getFieldKey(data, colIndex);
      if (!fieldKey) {
        throw new Error("Column is not enrichable");
      }

      setToast({
        message: `Starting agentic column enrichment for ${rowsToEnrich.length} cells...`,
        type: "info",
        isShowing: true,
      });

      // Process each row sequentially using agentic approach
      for (let i = 0; i < rowsToEnrich.length; i++) {
        const { row, index: rowIndex } = rowsToEnrich[i];
        const surgeonName = row[0].value;

        try {
          // Update progress
          if (i > 0 && i % 5 === 0) {
            setToast({
              message: `Processing ${i + 1}/${rowsToEnrich.length}: ${surgeonName}`,
              type: "info",
              isShowing: true,
            });
          }

          // Prepare context from other columns
        const rowPayload = buildRowContext(data, row);
        const payload = {
          rows: [
            {
              context: buildApiContextPayload(
                rowPayload.structuredFields,
                rowPayload.extraColumns,
                surgeonName,
              ),
              target_fields: [fieldKey],
              row_index: rowIndex,
            },
          ],
        };

          const response = await fetch(`${apiUrl}/api/enrich-medical/batch`, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
            },
            body: JSON.stringify(payload),
          });

          if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
          }

          const { task_id } = await response.json();
          await pollUntilComplete(task_id, rowIndex, () => {
            /* streaming updates applied in applyRowResults */
          });

          setData((prev) => {
            const fieldData = prev.rows[rowIndex][colIndex];
            if (fieldData?.value && fieldData.value !== "Information not found") {
              successfulCount++;
            }
            return prev;
          });

          processedCount++;

          // Small delay between requests
          if (i < rowsToEnrich.length - 1) {
            await new Promise(resolve => setTimeout(resolve, 100));
          }

        } catch (rowError) {
          console.error(`Error enriching row ${rowIndex} (${surgeonName}):`, rowError);
          
          // Remove loading state on error for this cell
          setData(prevData => {
            const errorRows = [...prevData.rows];
            const errorRow = [...errorRows[rowIndex]];
            errorRow[colIndex] = { ...errorRow[colIndex], loading: false };
            errorRows[rowIndex] = errorRow;
            return { ...prevData, rows: errorRows };
          });
          
          processedCount++;
        }
      }

      // Final success message
      setToast({
        message: `Agentic column enrichment completed: ${successfulCount}/${rowsToEnrich.length} cells enriched`,
        type: successfulCount > 0 ? "success" : "info",
        isShowing: true,
      });

    } catch (error) {
      console.error("Error during column enrichment:", error);
      
      // Reset loading state on error for all cells in column
      const errorRows = data.rows.map((row, rowIndex) => {
        const needsReset = rowsToEnrich.some(({ index }) => index === rowIndex);
        if (needsReset) {
          const newRow = [...row];
          newRow[colIndex] = { ...newRow[colIndex], loading: false };
          return newRow;
        }
        return row;
      });
      setData({ ...data, rows: errorRows });
      
      setToast({
        message: error instanceof Error ? error.message : "Agentic column enrichment failed",
        type: "error",
        isShowing: true,
      });
    }
  };

  const enrichTable = async () => {
    if (
      !data.headers[0]?.trim() ||
      !data.headers.slice(1).some((header: string) => header?.trim().length > 0)
    ) {
      setToast({
        message: "Please set the first column and at least one other header",
        type: "error",
        isShowing: true,
      });
      return;
    }

    if (!data.rows.map((row) => row[0]).some((cell) => cell?.value?.length)) {
      setToast({
        message: "Please specify a key in the first column",
        type: "error",
        isShowing: true,
      });
      return;
    }

    // Get rows that have names and need enrichment
    const rowsToEnrich = data.rows
      .map((row, index) => ({ row, index }))
      .filter(({ row }) => row[0]?.value?.trim());

    if (rowsToEnrich.length === 0) {
      setToast({
        message: "No rows with names found to enrich",
        type: "info",
        isShowing: true,
      });
      return;
    }

    // Set loading state for all enrichable cells
    const loadingRows = data.rows.map((row) => {
      if (!row[0]?.value?.trim()) return row;

      return row.map((cell, colIndex) => {
        const hasHeader = data.headers[colIndex]?.trim();
        const needsEnrichment = hasHeader && colIndex !== 0 && (!cell.value?.trim() || cell.value === "");
        return needsEnrichment ? { ...cell, loading: true } : cell;
      });
    });

    setData({ ...data, rows: loadingRows });

    try {
      let totalEnriched = 0;
      let successfulRows = 0;

      setToast({
        message: `Starting agentic table enrichment for ${rowsToEnrich.length} rows...`,
        type: "info",
        isShowing: true,
      });

      // Process each row sequentially using the agentic approach
      for (let i = 0; i < rowsToEnrich.length; i++) {
        const { row, index: rowIndex } = rowsToEnrich[i];
        const surgeonName = row[0].value;

        try {
          // Update progress
          if (i > 0 && i % 5 === 0) {
            setToast({
              message: `Processing row ${i + 1}/${rowsToEnrich.length}: ${surgeonName}`,
              type: "info",
              isShowing: true,
            });
          }

          const rowPayload = buildRowContext(data, row);
          const fieldsToEnrich = data.headers
            .map((header, index) => ({
              header,
              colIndex: index,
              key: getFieldKey(data, index),
            }))
            .filter(({ colIndex, header }) => {
              if (colIndex === 0) {
                return false;
              }

              const cellValue = row[colIndex]?.value?.trim();
              return header.trim() !== "" && (!cellValue || cellValue === "");
            })
            .map(({ key }) => key)
            .filter((key): key is string => Boolean(key));

          if (!fieldsToEnrich.length) {
            setData((prevData) => {
              const updatedRows = [...prevData.rows];
              const updatedRow = [...updatedRows[rowIndex]];
              data.headers.forEach((header, colIndex) => {
                if (colIndex > 0 && header.trim() !== "") {
                  updatedRow[colIndex] = { ...updatedRow[colIndex], loading: false };
                }
              });
              updatedRows[rowIndex] = updatedRow;
              return { ...prevData, rows: updatedRows };
            });
            continue;
          }

          const payload = {
            rows: [
              {
                context: buildApiContextPayload(
                  rowPayload.structuredFields,
                  rowPayload.extraColumns,
                  surgeonName,
                ),
                target_fields: fieldsToEnrich,
                row_index: rowIndex,
              },
            ],
          };

          const response = await fetch(`${apiUrl}/api/enrich-medical/batch`, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
            },
            body: JSON.stringify(payload),
          });

          if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
          }

          const { task_id } = await response.json();

          await pollUntilComplete(task_id, rowIndex);

          // Small delay between requests to be respectful to the API
          if (i < rowsToEnrich.length - 1) {
            await new Promise((resolve) => setTimeout(resolve, 100));
          }

        } catch (rowError) {
          console.error(`Error enriching row ${rowIndex} (${surgeonName}):`, rowError);

          setData((prevData) => {
            const errorRows = [...prevData.rows];
            const errorRow = [...errorRows[rowIndex]];
            data.headers.forEach((header, colIndex) => {
              if (colIndex > 0 && header.trim() !== "") {
                const cellValue = row[colIndex]?.value?.trim();
                if (!cellValue || cellValue === "") {
                  errorRow[colIndex] = { ...errorRow[colIndex], loading: false };
                }
              }
            });
            errorRows[rowIndex] = errorRow;
            return { ...prevData, rows: errorRows };
          });
        }
      }

      // Final success message
      setToast({
        message: `Agentic table enrichment completed: ${totalEnriched} fields enriched across ${successfulRows}/${rowsToEnrich.length} rows`,
        type: successfulRows > 0 ? "success" : "info",
        isShowing: true,
      });

    } catch (error) {
      console.error('Table enrichment error:', error);
      
      // Reset all loading states on error
      const errorRows = data.rows.map((row) =>
        row.map((cell) => ({ ...cell, loading: false }))
      );

      setData({ ...data, rows: errorRows });
      setToast({
        message: error instanceof Error ? error.message : "Agentic table enrichment failed",
        type: "error",
        isShowing: true,
      });
    }
  };

  // Edit column header
  const [editingHeader, setEditingHeader] = useState<number | null>(null);
  const [headerEditValue, setHeaderEditValue] = useState("");
  const headerInputRef = useRef<HTMLInputElement>(null);

  const startEditingHeader = (index: number) => {
    setEditingHeader(index);
    setHeaderEditValue(data.headers[index]);
  };

  const saveHeaderEdit = () => {
    if (editingHeader !== null) {
      const newHeaders = [...data.headers];
      newHeaders[editingHeader] = headerEditValue;
      setData({ ...data, headers: newHeaders });
      setEditingHeader(null);
    }
  };

  const handleHeaderKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter") {
      saveHeaderEdit();
    } else if (e.key === "Escape") {
      setEditingHeader(null);
    }
  };

  // Focus the input when editing starts
  useEffect(() => {
    if (isEditing && inputRef.current) {
      inputRef.current.focus();
    }
  }, [isEditing]);

  // Focus header input when editing header
  useEffect(() => {
    if (editingHeader !== null && headerInputRef.current) {
      headerInputRef.current.focus();
    }
  }, [editingHeader]);

  return (
    <motion.div
      className="w-full mb-40"
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5 }}
    >
      <div className="w-full overflow-x-auto overflow-y-visible">
        <table
          className="min-w-full border-separate border-spacing-0"
        >
          <thead>
            <tr>
              <th className="w-14 bg-white border border-gray-200 p-2 sticky left-0 top-0 z-20 first-cell text-blue-500 hover:text-blue-700 cursor-pointer">
                <div
                  className="flex align-center justify-center w-full"
                  onClick={enrichTable}
                >
                  <Sparkles size={18} />
                </div>
              </th>
              {data.headers.map((header, index) => (
                                <th
                  key={index}
                  className={`w-56 max-w-[220px] bg-white border border-gray-200 p-2 text-left relative h-12 ${
                    editingHeader === index
                      ? "z-30"
                      : index === 0
                      ? "sticky left-14 z-10"
                      : ""
                  }`}
                >
                  <div className="flex justify-between items-center group">
                    <div className="flex items-center flex-1 min-w-0 mr-2">
                      {editingHeader === index ? (
                        <input
                          ref={headerInputRef}
                          type="text"
                          value={headerEditValue}
                          onChange={(e) => setHeaderEditValue(e.target.value)}
                          onBlur={saveHeaderEdit}
                          onKeyDown={handleHeaderKeyDown}
                          className="w-full text-sm bg-white font-medium outline-none focus:outline-none focus:ring-0 focus:border-transparent"
                          placeholder="Enter column name..."
                        />
                      ) : (
                        <div
                          className="flex items-center min-w-0 flex-1"
                          onClick={() => startEditingHeader(index)}
                        >
                          <span className="font-medium overflow-hidden text-ellipsis whitespace-nowrap flex-1">
                            {header}
                          </span>
                          <button
                            className="ml-2 text-gray-400 hover:text-blue-500 p-1 rounded-full hover:bg-blue-50 transition-colors flex-shrink-0"
                            title="Edit column name"
                          >
                            <Pencil size={14} />
                          </button>
                        </div>
                      )}
                    </div>
                    {index !== 0 && (
                      <div className="flex space-x-1 flex-shrink-0">
                        <button
                          className="text-red-500 hover:text-red-700 p-1 rounded-full hover:bg-red-50"
                          onClick={() => deleteColumn(index)}
                          title="Delete column"
                        >
                          <Trash2 size={14} />
                        </button>
                        <button
                          className="text-blue-500 hover:text-blue-700 p-1 rounded-full hover:bg-blue-50"
                          onClick={() => enrichColumn(index)}
                          title="Enrich column using Tavily"
                        >
                          <Sparkles size={14} />
                        </button>
                      </div>
                    )}
                  </div>
                </th>
              ))}
              {data.headers.length < 5 && (
                <th
                  className={`w-14 bg-white border border-gray-200 p-2 text-center ${
                    data.headers.length === 4 ? "last-header" : ""
                  }`}
                >
                  <button
                    onClick={addColumn}
                    className="w-8 h-8 rounded-full bg-gray-50 hover:bg-blue-50 text-gray-400 hover:text-blue-500 flex items-center justify-center transition-colors mx-auto"
                    title="Add column (max 5)"
                  >
                    <Plus size={16} />
                  </button>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {data.rows.map((row, rowIndex) => (
              <tr
                key={rowIndex}
                className="hover:bg-blue-50/30 transition-colors"
              >
                <td
                  className={`bg-white border border-gray-200 p-2 text-center font-medium sticky left-0 ${
                    rowIndex === data.rows.length - 1
                      ? "last-row-first-cell"
                      : ""
                  }`}
                >
                  <div className="flex items-center justify-center gap-1">
                    <span className="text-sm">{rowIndex + 1}</span>
                    {row[0].value?.length && data.headers.slice(1).some(h => h.trim()) && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          enrichRow(rowIndex);
                        }}
                        className="ml-1 p-1 bg-blue-100 hover:bg-blue-200 rounded text-blue-600 transition-colors opacity-60 hover:opacity-100"
                        title={`Enrich all fields for ${row[0].value}`}
                        disabled={row.some((cell, idx) => idx > 0 && cell.loading)}
                      >
                        <Sparkles size={12} />
                      </button>
                    )}
                  </div>
                </td>
                {row.map((cell, colIndex) => (
                  <motion.td
                    key={colIndex}
                    className={`max-w-[150px] bg-white border border-gray-200 p-2 relative overflow-visible ${
                      rowIndex === data.rows.length - 1 &&
                      colIndex === row.length - 1 &&
                      data.headers.length === 5
                        ? "last-cell"
                        : ""
                    }`}
                    tabIndex={0}
                    onClick={() => focusCell(rowIndex, colIndex)}
                    onDoubleClick={() => enterEditMode(rowIndex, colIndex)}
                    onKeyDown={handleKeyDown}
                    data-enriched={cell.enriched ? "true" : "false"}
                  >
                    {activeCell?.row === rowIndex &&
                    activeCell?.col === colIndex &&
                    isEditing ? (
                      <input
                        ref={inputRef}
                        type="text"
                        value={editValue}
                        onChange={handleCellChange}
                        onBlur={saveCell}
                        onKeyDown={handleKeyDown}
                        className="w-full h-full p-0 border-0 outline-none bg-transparent focus:outline-none focus:ring-0 focus:border-transparent"
                      />
                    ) : (
                      <motion.div
                        className="w-full h-full min-h-6 flex items-center justify-between"
                        initial={
                          cell.enriched ? { opacity: 0 } : { opacity: 1 }
                        }
                        animate={{ opacity: 1 }}
                        transition={{ duration: 0.3 }}
                      >
                        {cell.loading ? (
                          <div className="flex items-center justify-left w-full">
                            <div className="w-5 h-5 border-2 border-blue-500 border-t-transparent rounded-full animate-spin"></div>
                            <span className="ml-2 text-sm text-gray-500">
                              Enriching...
                            </span>
                          </div>
                        ) : (
                          <>
                            <span
                              className={`w-full
                              ${
                                cell.enriched
                                  ? "text-green-700 font-medium"
                                  : ""
                              }`}
                            >
                              {cell.value}
                            </span>

                            {cell.sources?.length ? (
                              <>
                                <SourcesTooltip
                                  sources={cell.sources}
                                  open={
                                    tooltipOpenCell?.row === rowIndex &&
                                    tooltipOpenCell?.col === colIndex
                                  }
                                  setOpen={(isOpen: boolean) => {
                                    console.log("isOpen", isOpen);
                                    setTooltipOpenCell(
                                      isOpen
                                        ? { row: rowIndex, col: colIndex }
                                        : null
                                    );
                                  }}
                                />
                              </>
                            ) : null}
                          </>
                        )}
                      </motion.div>
                    )}
                  </motion.td>
                ))}
                {data.headers.length < 5 && (
                  <td
                    className={`w-14 bg-white border border-gray-200 p-2 text-center ${
                      rowIndex === data.rows.length - 1 ? "last-cell" : ""
                    }`}
                  ></td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        <div
          className="mt-2 bg-gray-100 p-0 text-gray-400 text-center rounded-md hover:bg-gray-200 cursor-pointer transition-colors"
          onClick={addRow}
        >
          <button
            className="w-8 h-8 flex items-center justify-center transition-colors mx-auto"
            title="Add row"
          >
            <Plus size={16} />
          </button>
        </div>
      </div>
    </motion.div>
  );
};

export default Spreadsheet;
