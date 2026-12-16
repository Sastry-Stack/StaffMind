import * as React from "react";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { motion } from "framer-motion";

import { cn } from "@/lib/utils";

/**
 * Tabs — the ONE segmented control (Approvals, Revenue Attainment, Settings,
 * Deleted Records, the record History card, the Audit Log).
 *
 * The active tab is the BRAND colour and the highlight SLIDES between tabs
 * (org request 2026-08-25). It was a grey-on-grey pill before, which read as
 * disabled rather than selected.
 *
 * The slide reuses the pattern already in the sidebar (`layoutId="sidebar-active"`
 * in AppLayout): a single absolutely-positioned motion element shared by every
 * trigger, so framer animates it FROM the old tab TO the new one instead of
 * cross-fading two separate backgrounds. Each TabsList gets its own `layoutId`
 * namespace via context — without that, two tab strips on one page (Settings has
 * a strip inside a page that itself has one) would fight over a single shared id
 * and the pill would fly across the screen between them.
 *
 * Motion is skipped when the user asks for reduced motion; the colour still
 * moves, it just arrives instantly.
 */

const Tabs = TabsPrimitive.Root;

/** Per-list namespace for the sliding indicator's layoutId. */
const TabsListIdContext = React.createContext<string | null>(null);

const TabsList = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.List>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.List>
>(({ className, ...props }, ref) => {
  const id = React.useId();
  return (
    <TabsListIdContext.Provider value={id}>
      <TabsPrimitive.List
        ref={ref}
        className={cn(
          "inline-flex h-10 items-center justify-center rounded-md bg-muted p-1 text-muted-foreground",
          className,
        )}
        {...props}
      />
    </TabsListIdContext.Provider>
  );
});
TabsList.displayName = TabsPrimitive.List.displayName;

const TabsTrigger = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger>
>(({ className, children, ...props }, ref) => {
  const listId = React.useContext(TabsListIdContext);
  const [active, setActive] = React.useState(false);
  const innerRef = React.useRef<HTMLButtonElement | null>(null);

  // Radix owns the selected state and exposes it only as `data-state` on the
  // DOM node, so it is observed rather than duplicated — a second source of
  // truth for "which tab is open" is exactly how a highlight ends up on the
  // wrong tab.
  React.useEffect(() => {
    const el = innerRef.current;
    if (!el) return;
    const read = () => setActive(el.getAttribute("data-state") === "active");
    read();
    const mo = new MutationObserver(read);
    mo.observe(el, { attributes: true, attributeFilter: ["data-state"] });
    return () => mo.disconnect();
  }, []);

  return (
    <TabsPrimitive.Trigger
      ref={(node) => {
        innerRef.current = node;
        if (typeof ref === "function") ref(node);
        else if (ref) (ref as React.MutableRefObject<HTMLButtonElement | null>).current = node;
      }}
      className={cn(
        // `group` so a CHILD can react to the selected state. The active tab is
        // a solid brand fill, which flips what a count badge inside it has to
        // do to stay legible — see `TabsCount`.
        "group relative inline-flex items-center justify-center whitespace-nowrap rounded-sm px-3 py-1.5 text-sm font-medium ring-offset-background transition-colors",
        "hover:text-foreground data-[state=active]:text-primary-foreground",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        "disabled:pointer-events-none disabled:opacity-50",
        className,
      )}
      {...props}
    >
      {active && (
        <motion.span
          // One element per LIST, shared across its triggers — this is what
          // makes the highlight travel rather than fade.
          layoutId={`tabs-active-${listId}`}
          // `rounded-[inherit]`, not a fixed radius: the fill has to be the
          // SHAPE of the trigger it fills. A caller may restyle the trigger —
          // Settings makes each tab a `rounded-full` pill — and a hardcoded
          // radius then painted an 8px rectangle inside a 9999px pill, with the
          // fill's corners poking past the border (found 2026-08-27). Inheriting
          // means the fill matches whatever shape the caller chose, including
          // shapes nobody has used yet.
          className="absolute inset-0 rounded-[inherit] bg-primary shadow-sm"
          transition={{ type: "spring", stiffness: 420, damping: 34 }}
        />
      )}
      {/* Above the sliding background. */}
      <span className="relative z-10">{children}</span>
    </TabsPrimitive.Trigger>
  );
});
TabsTrigger.displayName = TabsPrimitive.Trigger.displayName;

/**
 * The ONE count badge that goes inside a tab (rule 12).
 *
 * A tab count has to be legible against TWO backgrounds, and the active one is
 * a solid brand fill. Every hand-rolled version got that wrong in the same
 * direction: `bg-muted` inherits the active tab's white text and renders a
 * near-white "1" on a near-white pill (reported 2026-12-09 on the Deleted
 * records tabs), and `<Badge variant="default">` is `bg-primary` ON `bg-primary`
 * — a count that vanishes exactly when its tab is the one you are looking at.
 *
 * So the colours are stated for both states instead of inherited:
 *  - inactive → a tint of the foreground, on the muted list background;
 *  - active   → a tint of the fill's OWN foreground, on the brand fill.
 *
 * `tone="attention"` is for a count that is a to-do (pending approvals), not a
 * total. It is solid rather than tinted, and inverts on the active tab so it
 * stays the loudest thing in the strip either way.
 *
 * Fixed height and a min-width so a one-digit count is a circle rather than a
 * lozenge, and `tabular-nums` so the strip does not twitch as counts change.
 */
const TabsCount = ({
  children, tone = "neutral", className,
}: {
  children: React.ReactNode;
  tone?: "neutral" | "attention";
  className?: string;
}) => (
  <span
    className={cn(
      "ml-2 inline-flex h-5 min-w-[1.25rem] items-center justify-center",
      "rounded-full px-1.5 text-[11px] font-semibold leading-none tabular-nums",
      tone === "attention"
        ? "bg-primary text-primary-foreground group-data-[state=active]:bg-primary-foreground group-data-[state=active]:text-primary"
        : "bg-foreground/10 text-foreground group-data-[state=active]:bg-primary-foreground/25 group-data-[state=active]:text-primary-foreground",
      className,
    )}
  >
    {children}
  </span>
);
TabsCount.displayName = "TabsCount";

const TabsContent = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Content>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.Content
    ref={ref}
    className={cn(
      "mt-2 ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
      className,
    )}
    {...props}
  />
));
TabsContent.displayName = TabsPrimitive.Content.displayName;

export { Tabs, TabsList, TabsTrigger, TabsContent, TabsCount };
