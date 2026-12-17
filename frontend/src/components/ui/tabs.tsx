import * as React from "react";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { motion } from "framer-motion";

import { cn } from "@/lib/utils";


const Tabs = TabsPrimitive.Root;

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
          layoutId={`tabs-active-${listId}`}
          className="absolute inset-0 rounded-[inherit] bg-primary shadow-sm"
          transition={{ type: "spring", stiffness: 420, damping: 34 }}
        />
      )}
      <span className="relative z-10">{children}</span>
    </TabsPrimitive.Trigger>
  );
});
TabsTrigger.displayName = TabsPrimitive.Trigger.displayName;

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
