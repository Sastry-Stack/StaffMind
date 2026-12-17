import { useState } from 'react';
import { Eye } from 'lucide-react';

import { EmptyState, LoadingState, PageHeader } from '@/components/enterprise';
import { FollowBox } from '@/components/research/FollowBox';
import { FollowedTable } from '@/components/research/FollowedTable';
import { NewItemsFeed } from '@/components/research/NewItemsFeed';
import { SpendTab } from '@/components/research/SpendTab';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useAuth } from '@/contexts/AuthContext';
import useDocumentTitle from '@/hooks/useDocumentTitle';
import { RESEARCH_SPEND_ROLES } from '@/lib/roleGates';
import { useOrgSettings } from '@/lib/useOrgSettings';

const Following = () => {
  useDocumentTitle('Following');
  const { user } = useAuth();
  const canSeeSpend = RESEARCH_SPEND_ROLES.includes(user?.role ?? '');
  const [tab, setTab] = useState('items');
  const [version, setVersion] = useState(0);
  const settings = useOrgSettings();
  const loaded = settings.status === 'ok' || settings.status === 'partial';
  const enabled = loaded && settings.data.research_available === true;

  if (!enabled) {
    return (
      <div className="mx-auto flex w-full max-w-6xl flex-col gap-3 sm:gap-4">
        <PageHeader title="Following" icon={Eye} className="mb-0" />
        {settings.status === 'loading' ? (
          <LoadingState rows={2} />
        ) : (
          <EmptyState
            title="Nothing to follow here"
            message="Company research is off for your organization."
          />
        )}
      </div>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-3 sm:gap-4">
      <PageHeader
        title="Following"
        icon={Eye}
        className="mb-0"
        description="Every company and person we research. Add anyone else here."
      />
      <FollowBox onFollowed={() => setVersion((v) => v + 1)} />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="items">New items</TabsTrigger>
          <TabsTrigger value="companies">Companies</TabsTrigger>
          <TabsTrigger value="people">People</TabsTrigger>
          {canSeeSpend && <TabsTrigger value="spend">Spend</TabsTrigger>}
        </TabsList>
        <TabsContent value="items" className="mt-3">
          <NewItemsFeed key={version} />
        </TabsContent>
        <TabsContent value="companies" className="mt-3">
          <FollowedTable kind="company" reloadKey={version} />
        </TabsContent>
        <TabsContent value="people" className="mt-3">
          <FollowedTable kind="person" reloadKey={version} />
          <p className="mt-2 text-xs text-muted-foreground">
            A person is researched when they are added or followed, and when someone asks; their news
            comes from public professional sources only.
          </p>
        </TabsContent>
        {canSeeSpend && (
          <TabsContent value="spend" className="mt-3">
            <SpendTab />
          </TabsContent>
        )}
      </Tabs>
    </div>
  );
};

export default Following;
