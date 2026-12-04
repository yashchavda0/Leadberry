"use client";

import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { GripVertical } from "lucide-react";
import { Button } from "@/components/ui/button";

export default function SortableItem({ id, label, disabled, children, className = "" }: { id: string; label: string; disabled?: boolean; children: React.ReactNode; className?: string }) {
  const sortable = useSortable({ id, disabled });
  return <div ref={sortable.setNodeRef} style={{ transform: CSS.Transform.toString(sortable.transform), transition: sortable.transition, opacity: sortable.isDragging ? 0.45 : 1 }} className={`builder-sortable ${className}`}>
    <Button type="button" size="icon" variant="ghost" title={`Move ${label}`} aria-label={`Move ${label}`} disabled={disabled} className="builder-drag-handle" {...sortable.attributes} {...sortable.listeners}><GripVertical size={16} /></Button>{children}
  </div>;
}