"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { type UserSettings } from "@/lib/schemas/settings";
import { apiErrorMessage, apiFetch, downloadFile } from "@/lib/api";
import { ErrorAlert } from "@/components/error-alert";

export default function SettingsPage() {
  const [settings, setSettings] = useState<UserSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<string | null>(null);

  // Form state
  const [companyName, setCompanyName] = useState("");
  const [incomeType, setIncomeType] = useState<"services" | "goods">("services");
  const [activityStart, setActivityStart] = useState("");

  useEffect(() => {
    const fetchSettings = async () => {
      try {
        setLoading(true);
        const response = await apiFetch("/api/settings");
        if (!response.ok) {
          throw new Error(await apiErrorMessage(response, "Failed to fetch settings"));
        }
        const data: UserSettings = await response.json();
        setSettings(data);
        setCompanyName(data.company_name || "");
        setIncomeType(data.income_type);
        setActivityStart(data.activity_start_date || "");
      } catch (err) {
        setError(err instanceof Error ? err.message : "Unknown error");
      } finally {
        setLoading(false);
      }
    };

    fetchSettings();
  }, []);

  const handleSave = async () => {
    try {
      setSaving(true);
      setError(null);
      setSuccessMessage(null);

      const response = await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          company_name: companyName || null,
          income_type: incomeType,
          activity_start_date: activityStart || null,
        }),
      });

      if (!response.ok) {
        throw new Error(await apiErrorMessage(response, "Failed to save settings"));
      }

      const data: UserSettings = await response.json();
      setSettings(data);
      setSuccessMessage("Settings saved successfully!");

      // Clear success message after 3 seconds
      setTimeout(() => setSuccessMessage(null), 3000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  };

  const handleExport = async (kind: "excel" | "zip" | "backup", fallbackName: string) => {
    setExporting(kind);
    setExportError(null);
    try {
      setExportError(await downloadFile(`/api/reports/${kind}`, fallbackName));
    } finally {
      setExporting(null);
    }
  };

  if (loading) {
    return (
      <div className="container mx-auto p-8">
        <p>Loading settings...</p>
      </div>
    );
  }

  return (
    <div className="container mx-auto p-8 max-w-2xl">
      {/* Header */}
      <div className="mb-6">
        <h1 className="text-3xl font-bold">Settings</h1>
        <p className="text-muted-foreground">
          Configure your Tevildo preferences
        </p>
      </div>

      {/* Success message */}
      {successMessage && (
        <div className="mb-4 p-3 bg-green-50 dark:bg-green-950 text-green-900 dark:text-green-100 rounded-md text-sm">
          {successMessage}
        </div>
      )}

      {/* Error message */}
      {error && (
        <div className="mb-4">
          <ErrorAlert message={error} />
        </div>
      )}

      {/* Company Settings */}
      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Company Information</CardTitle>
          <CardDescription>
            This name will appear in the dashboard header and future reports
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="space-y-4">
            <div>
              <Label htmlFor="company_name">Company Name</Label>
              <Input
                id="company_name"
                type="text"
                placeholder="Your company or name"
                value={companyName}
                onChange={(e) => setCompanyName(e.target.value)}
                className="mt-1"
              />
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Monotributo Settings */}
      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Monotributo Configuration</CardTitle>
          <CardDescription>
            Configure how category limits are calculated
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="space-y-4">
            <div>
              <Label>Income Type</Label>
              <p className="text-sm text-muted-foreground mb-3">
                Select whether you primarily provide services or sell goods. This affects which category limits apply to you.
              </p>
              <div className="flex gap-4">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="radio"
                    name="income_type"
                    value="services"
                    checked={incomeType === "services"}
                    onChange={() => setIncomeType("services")}
                    className="w-4 h-4"
                  />
                  <span>Services (Locaciones y/o prestaciones)</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="radio"
                    name="income_type"
                    value="goods"
                    checked={incomeType === "goods"}
                    onChange={() => setIncomeType("goods")}
                    className="w-4 h-4"
                  />
                  <span>Goods (Venta de bienes)</span>
                </label>
              </div>
            </div>

            <div className="pt-4 border-t">
              <Label htmlFor="activity_start_date">Inicio de actividad (alta en Monotributo)</Label>
              <p className="text-sm text-muted-foreground mb-2" id="activity_start_help">
                With less than 12 months of activity, ARCA annualizes your income at each recategorization
                (once a full calendar semester has passed). Leave empty if you have 12 months or more.
              </p>
              <Input
                id="activity_start_date"
                type="date"
                aria-describedby="activity_start_help"
                value={activityStart}
                onChange={(e) => setActivityStart(e.target.value)}
                className="w-48"
              />
            </div>

            {settings?.current_category && (
              <div className="pt-4 border-t">
                <Label>Current Category</Label>
                <p className="text-sm text-muted-foreground">
                  Category <strong>{settings.current_category}</strong> - Change this from the dashboard by clicking on a category row.
                </p>
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Save Button */}
      <div className="flex justify-end">
        <Button onClick={handleSave} disabled={saving}>
          {saving ? "Saving..." : "Save Settings"}
        </Button>
      </div>

      {/* Export & Backup */}
      <Card className="mt-6">
        <CardHeader>
          <CardTitle>Export & Backup</CardTitle>
          <CardDescription>
            Download reports and backups of your data
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="space-y-4">
            <ErrorAlert message={exportError} />
            <div className="flex flex-col gap-3">
              <div>
                <Button
                  variant="outline"
                  className="w-full justify-start"
                  disabled={exporting !== null}
                  onClick={() => handleExport("excel", "tevildo-report.xlsx")}
                >
                  {exporting === "excel" ? "Preparing Excel..." : "Download Excel Report"}
                </Button>
                <p className="text-xs text-muted-foreground mt-1">
                  Monotributo windows (exclusión, recategorizaciones) with their locked invoices and monthly breakdown
                </p>
              </div>

              <div>
                <Button
                  variant="outline"
                  className="w-full justify-start"
                  disabled={exporting !== null}
                  onClick={() => handleExport("zip", "tevildo-invoices.zip")}
                >
                  {exporting === "zip" ? "Preparing ZIP..." : "Download ZIP with PDFs"}
                </Button>
                <p className="text-xs text-muted-foreground mt-1">
                  PDFs of the windows&apos; locked invoices grouped by month + Excel report
                </p>
              </div>

              <div className="pt-2 border-t">
                <Button
                  variant="outline"
                  className="w-full justify-start"
                  disabled={exporting !== null}
                  onClick={() => handleExport("backup", "tevildo-backup.zip")}
                >
                  {exporting === "backup" ? "Preparing backup..." : "Download Full Backup"}
                </Button>
                <p className="text-xs text-muted-foreground mt-1">
                  Complete backup with all PDFs and data (all invoices, all statuses)
                </p>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
