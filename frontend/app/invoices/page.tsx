"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
Table,
TableBody,
TableCell,
TableHead,
TableHeader,
TableRow,
} from "@/components/ui/table";
import {
AlertDialog,
AlertDialogAction,
AlertDialogCancel,
AlertDialogContent,
AlertDialogDescription,
AlertDialogFooter,
AlertDialogHeader,
AlertDialogTitle,
AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { type Invoice } from "@/lib/schemas/invoice";
import { type LoadResult, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { ErrorAlert } from "@/components/error-alert";

interface InvoiceListResponse {
invoices: Invoice[];
total: number;
skip: number;
limit: number;
}

export default function InvoicesPage() {
const [invoices, setInvoices] = useState<Invoice[]>([]);
const [loading, setLoading] = useState(true);
const [error, setError] = useState<string | null>(null);
const [actionError, setActionError] = useState<string | null>(null);
const router = useRouter();

const requestInvoices = () =>
    loadJson<InvoiceListResponse>("/api/invoices", "Failed to fetch invoices");

const applyInvoices = (result: LoadResult<InvoiceListResponse | null>) => {
    setInvoices(result.data?.invoices ?? []);
    setError(result.error);
    setLoading(false);
};

// Reload (retry button, after a delete): reset state, then load
const fetchInvoices = async () => {
    setLoading(true);
    setError(null);
    applyInvoices(await requestInvoices());
};

useEffect(() => {
    // State is applied in the promise callback, not in the effect body
    requestInvoices().then(applyInvoices);
}, []);

const handleDelete = async (invoiceId: string) => {
    setActionError(null);
    try {
    const response = await apiFetch(`/api/invoices/${invoiceId}`, {
        method: "DELETE",
    });

    if (!response.ok) {
        // Keep the list visible; show the failure above it
        setActionError(await apiErrorMessage(response, "Failed to delete invoice"));
        return;
    }

    // Refresh the invoice list
    await fetchInvoices();
    } catch {
    setActionError("Could not reach the server. Please try again.");
    }
};

const getStatusBadge = (status: string, isLocked: boolean) => {
    // Don't show status badge when locked - the lock badge is sufficient
    if (isLocked) {
    return null;
    }

    const variants: Record<string, "default" | "secondary" | "destructive"> = {
    UPLOADED: "secondary",
    PARSED: "default",
    NEEDS_REVIEW: "destructive",
    };
    return <Badge variant={variants[status] || "default"}>{status}</Badge>;
};

const formatDate = (dateString: string) => {
    return new Date(dateString).toLocaleString();
};

if (loading) {
    return (
    <div className="container mx-auto p-8">
        <p>Loading invoices...</p>
    </div>
    );
}

if (error) {
    return (
    <div className="container mx-auto p-8">
        <ErrorAlert message={error} onRetry={fetchInvoices} />
    </div>
    );
}

return (
    <div className="container mx-auto p-8">
    <div className="mb-6">
        <h1 className="text-3xl font-bold">Invoices</h1>
        <p className="text-muted-foreground">Manage your uploaded invoices</p>
    </div>

    {actionError && (
        <div className="mb-6">
        <ErrorAlert message={actionError} />
        </div>
    )}

    <div className="rounded-md border">
        <Table>
        <TableHeader>
            <TableRow>
            <TableHead>Status</TableHead>
            <TableHead>Uploaded At</TableHead>
            <TableHead>Invoice Number</TableHead>
            <TableHead>Client</TableHead>
            <TableHead>Total (ARS)</TableHead>
            <TableHead className="text-right">Actions</TableHead>
            </TableRow>
        </TableHeader>
        <TableBody>
            {invoices.length === 0 ? (
            <TableRow>
                <TableCell colSpan={6} className="text-center text-muted-foreground">
                No invoices found
                </TableCell>
            </TableRow>
            ) : (
            invoices.map((invoice) => (
                <TableRow
                key={invoice.id}
                className="cursor-pointer hover:bg-muted/50"
                onClick={() => router.push(`/invoices/${invoice.id}`)}
                >
                <TableCell>
                  <div className="flex items-center gap-2">
                    {getStatusBadge(invoice.status, invoice.locked_at !== null)}
                    {invoice.locked_at && (
                      <Badge variant="outline" className="text-xs">
                        🔒 Locked
                      </Badge>
                    )}
                  </div>
                </TableCell>
                <TableCell>{formatDate(invoice.uploaded_at)}</TableCell>
                <TableCell>{invoice.invoice_number || "—"}</TableCell>
                <TableCell>{invoice.client_name || "—"}</TableCell>
                <TableCell>
                    {invoice.total_ars
                    ? invoice.total_ars.toLocaleString("es-AR", {
                        style: "currency",
                        currency: "ARS",
                        })
                    : "—"}
                </TableCell>
                <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                    {/* Locked invoices are permanent records: no delete */}
                    {invoice.locked_at === null && (
                    <AlertDialog>
                    <AlertDialogTrigger asChild>
                        <Button variant="destructive" size="sm">
                        Delete
                        </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                        <AlertDialogHeader>
                        <AlertDialogTitle>Delete Invoice</AlertDialogTitle>
                        <AlertDialogDescription>
                            Are you sure you want to delete this invoice? This will
                            permanently remove the invoice and its PDF file from the
                            system. This action cannot be undone.
                        </AlertDialogDescription>
                        </AlertDialogHeader>
                        <AlertDialogFooter>
                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                        <AlertDialogAction
                            onClick={() => handleDelete(invoice.id)}
                            className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                        >
                            Delete
                        </AlertDialogAction>
                        </AlertDialogFooter>
                    </AlertDialogContent>
                    </AlertDialog>
                    )}
                </TableCell>
                </TableRow>
            ))
            )}
        </TableBody>
        </Table>
    </div>
    </div>
);
}
