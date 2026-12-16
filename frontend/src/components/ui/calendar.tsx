import * as React from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { DayPicker } from "react-day-picker";

import { cn } from "@/lib/utils";
import { CalendarDropdown } from "@/components/ui/calendar-dropdown";
import { buttonVariants } from "@/components/ui/button";

export type CalendarProps = React.ComponentProps<typeof DayPicker>;

function Calendar({ className, classNames, showOutsideDays = true, ...props }: CalendarProps) {
  return (
    <DayPicker
      showOutsideDays={showOutsideDays}
      className={cn("p-3", className)}
      classNames={{
        months: "flex flex-col sm:flex-row space-y-4 sm:space-x-4 sm:space-y-0",
        month: "space-y-4",
        caption: "flex justify-center pt-1 relative items-center",
        // inline-flex + gap so the dropdown chevron sits BESIDE the label. As a
        // block it wrapped onto a second line, which is what made the month and
        // year controls look tall and lopsided. Harmless in the plain caption,
        // where this element holds a single text node.
        caption_label: "inline-flex items-center gap-1 text-sm font-medium whitespace-nowrap",
        // Dropdown caption (captionLayout="dropdown-buttons").
        //
        // The native <select> is replaced by our own Select — see
        // components/ui/calendar-dropdown.tsx for why (the browser draws the
        // option list, so it could never match the theme). What is left here is
        // the caption's own chrome: ONE bordered group holding both controls,
        // split by a divider, rather than two separately-bordered pills.
        //
        // Month is wider than year, so neither gets a fixed width — it would
        // either clip "September" or leave a gap after "May".
        caption_dropdowns: cn(
          "inline-flex items-center overflow-hidden rounded-lg border border-input",
          "bg-background shadow-sm divide-x divide-input",
        ),
        dropdown_month: "relative",
        dropdown_year: "relative",
        // The visually-hidden <label> per dropdown. Its default class is a no-op
        // in Tailwind, so without this the words "Month:"/"Year:" print inside
        // the caption.
        vhidden: "sr-only",
        nav: "space-x-1 flex items-center",
        nav_button: cn(
          buttonVariants({ variant: "outline" }),
          "h-7 w-7 bg-transparent p-0 opacity-50 hover:opacity-100",
        ),
        nav_button_previous: "absolute left-1",
        nav_button_next: "absolute right-1",
        table: "w-full border-collapse space-y-1",
        head_row: "flex",
        head_cell: "text-muted-foreground rounded-md w-9 font-normal text-[0.8rem]",
        row: "flex w-full mt-2",
        cell: "h-9 w-9 text-center text-sm p-0 relative [&:has([aria-selected].day-range-end)]:rounded-r-md [&:has([aria-selected].day-outside)]:bg-accent/50 [&:has([aria-selected])]:bg-accent first:[&:has([aria-selected])]:rounded-l-md last:[&:has([aria-selected])]:rounded-r-md focus-within:relative focus-within:z-20",
        day: cn(buttonVariants({ variant: "ghost" }), "h-9 w-9 p-0 font-normal aria-selected:opacity-100"),
        day_range_end: "day-range-end",
        day_selected:
          "bg-primary text-primary-foreground hover:bg-primary hover:text-primary-foreground focus:bg-primary focus:text-primary-foreground",
        day_today: "bg-accent text-accent-foreground",
        day_outside:
          "day-outside text-muted-foreground opacity-50 aria-selected:bg-accent/50 aria-selected:text-muted-foreground aria-selected:opacity-30",
        day_disabled: "text-muted-foreground opacity-50",
        day_range_middle: "aria-selected:bg-accent aria-selected:text-accent-foreground",
        day_hidden: "invisible",
        ...classNames,
      }}
      components={{
        IconLeft: ({ ..._props }) => <ChevronLeft className="h-4 w-4" />,
        IconRight: ({ ..._props }) => <ChevronRight className="h-4 w-4" />,
        // Sized down and muted: the default dropdown chevron is as large as the
        // label beside it, which read as clutter rather than an affordance.
        // Our themed month/year control, in place of the native <select>.
        Dropdown: CalendarDropdown,
      }}
      {...props}
    />
  );
}
Calendar.displayName = "Calendar";

export { Calendar };
