/**
 * 路由表（冻结）。页面只通过这里挂载；feature 内部可自建子栈。
 * 根栈：Splash（冷启动门，token 恢复 + bootstrap）→ Login → Consent → Tabs。
 * 四个 Tab：消息 / 通讯录 / 发现 / 我（四格顺序）—— 没有第五个，也没有管理端入口。
 * 「她的生活」「她的日常」都在「发现」里，是栈页。
 */

import { Ionicons } from '@expo/vector-icons';
import { createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import {
  getStateFromPath as defaultGetStateFromPath,
  useNavigation,
  type NavigatorScreenParams,
} from '@react-navigation/native';
import {
  CommonActions,
  DefaultTheme,
  NavigationContainer,
  Theme as NavTheme,
  useNavigationContainerRef,
  type LinkingOptions,
  type RouteProp,
} from '@react-navigation/native';
import { createNativeStackNavigator, type NativeStackNavigationProp } from '@react-navigation/native-stack';
import React, { useCallback, useEffect, useRef } from 'react';
import { BackHandler, Platform, ToastAndroid, useWindowDimensions } from 'react-native';

import { AppBar, ErrorState, Loading, Screen } from '../components/ui';
import AuthScreen, { ConsentScreen } from '../features/auth';
import CallScreen from '../features/messages/CallScreen';
import VideoCallScreen from '../features/messages/VideoCallScreen';
import FavoritesScreen from '../features/messages/FavoritesScreen';
import GlobalSearchScreen from '../features/messages/GlobalSearchScreen';
import CastScreen from '../features/cast';
import ProfileScreen from '../features/cast/ProfileScreen';
import { AssetsScreen } from '../features/cast/AssetsScreen';
import CharacterScreen from '../features/character';
import CreateGroup from '../features/messages/CreateGroup';
import DirectChat from '../features/messages/DirectChat';
import ChatInfoScreen from '../features/messages/ChatInfoScreen';
import GroupChat from '../features/messages/GroupChat';
import LifeView from '../features/world/LifeView';
import MeScreen from '../features/me';
import ProfileEditScreen from '../features/me/ProfileEditScreen';
import InsightsScreen from '../features/me/InsightsScreen';
import AchievementsScreen from '../features/me/AchievementsScreen';
import DiaryScreen from '../features/me/DiaryScreen';
import MessagesScreen from '../features/messages';
import DiscoverScreen from '../features/discover';
import MomentsScreen from '../features/moments';
import SettingsScreen from '../features/settings';
import PluginsScreen from '../features/settings/PluginsScreen';
import MemoryBankScreen from '../features/settings/MemoryBankScreen';
import KnowledgeBaseScreen from '../features/settings/KnowledgeBaseScreen';
import AccountScreen from '../features/settings/AccountScreen';
import ChangePasswordScreen from '../features/settings/ChangePasswordScreen';
import ConsentScreen2 from '../features/settings/ConsentScreen';
import DataExportScreen from '../features/settings/DataExportScreen';
import DevicesScreen from '../features/settings/DevicesScreen';
import AppLockScreen from '../features/settings/AppLockScreen';
import DeviceSenseScreen from '../features/settings/DeviceSenseScreen';
import DshEngineScreen from '../features/settings/DshEngineScreen';
import AiSettingsScreen from '../features/settings/AiSettingsScreen';
import VoiceProviderScreen from '../features/settings/VoiceProviderScreen';
import DiagnosticsScreen from '../features/settings/DiagnosticsScreen';
import FeedbackScreen from '../features/settings/FeedbackScreen';
import AboutScreen from '../features/settings/AboutScreen';
import NoticeCenterScreen from '../features/settings/NoticeCenterScreen';
import MarketScreen from '../features/market/MarketScreen';
import WorldScreen from '../features/world';
import StorylineEditorScreen from '../features/world/StorylineEditorScreen';
import WorldBibleScreen from '../features/world/WorldBibleScreen';
import { useApp, type SessionStatus } from '../store/appStore';
import type { Bootstrap } from '../shared/contracts';
import { useTheme } from '../theme/ThemeProvider';
import { floatingTabBarStyle } from './tabBar';
import { setRootNavigation } from './appNavigate';

// ---------------------------------------------------------------------------
// 参数表：根栈 + 深层路由。深链路径见下方 linking.config。
// ---------------------------------------------------------------------------

export type MainTabParamList = {
  Messages: undefined;
  Cast: undefined;
  Discover: undefined;
  Me: undefined;
};

export type RootStackParamList = {
  Splash: undefined;
  Login: undefined;
  Consent: undefined;
  Main: NavigatorScreenParams<MainTabParamList> | undefined;
  // /chat/:cid
  Chat: { cid: string };
  // /chat/:cid/info（单聊「聊天信息」页，入口是顶栏唯一的「⋯」）
  ChatInfo: { cid: string };
  // /group/:roomId
  Group: { roomId: string; name?: string };
  // /group/new
  CreateGroup: undefined;
  // /call/:cid
  Call: { cid: string };
  // /video-call/:cid
  VideoCall: { cid: string };
  // /cast/:cid
  CastProfile: { cid: string };
  // /character/new
  CharacterNew: undefined;
  // /discover/life（可选 ?cid= 指定初始角色）
  Life: { cid?: string };
  // /discover/moments
  Moments: undefined;
  // /world/today（旧深链别名，仍指向生活页）
  WorldToday: undefined;
  // /settings
  Settings: undefined;
  // /settings/plugins
  Plugins: undefined;
  // /settings/memories
  MemoryBank: undefined;
  // /settings/knowledge
  KnowledgeBase: undefined;
  // /me/profile
  MeProfile: undefined;
  // /me/insights、/me/achievements、/me/diary
  MeInsights: undefined;
  MeAchievements: undefined;
  MeDiary: undefined;
  // /cast/:cid/assets
  CastAssets: { cid: string };
  // /search、/favorites
  Search: undefined;
  Favorites: undefined;
  // /notices
  Notices: undefined;
  // /settings/account*（账号与安全）
  SettingsAccount: undefined;
  SettingsPassword: undefined;
  SettingsConsent: undefined;
  SettingsExport: undefined;
  SettingsDevices: undefined;
  // /settings/app-lock（应用锁：生物识别 / 6 位 PIN）
  SettingsAppLock: undefined;
  // /settings/device-sense（设备感知：电量 / 位置城市 / 应用使用摘要）
  DeviceSense: undefined;
  DshEngine: undefined;
  // /settings/ai、/settings/voice-ai、/settings/diagnostics、/settings/feedback、/settings/about
  SettingsAi: undefined;
  SettingsVoiceAi: undefined;
  SettingsDiagnostics: undefined;
  SettingsAbout: undefined;
  // /world/storyline、/world/bible
  WorldStoryline: undefined;
  WorldBible: undefined;
  // 意见反馈支持预填（从聊天信息页「投诉」进来带类别与角色上下文）
  SettingsFeedback: { kind?: string; content?: string } | undefined;
  // /market（全屏插件与技能市场；可带初始搜索词 q 与直达条目 itemId）
  Market: { q?: string; itemId?: string; item?: string } | undefined;
};

const Stack = createNativeStackNavigator<RootStackParamList>();
const Tabs = createBottomTabNavigator<MainTabParamList>();

/** 取当前激活角色 id（世界线 / 回放等深层屏复用）。 */
function activeCid(boot: Bootstrap | null): string {
  return boot?.active_character_id || boot?.characters?.[0]?.id || '';
}

/** 角色名兜底：bootstrap 里查不到时回空串，屏内自己再兜一次。 */
function characterName(boot: Bootstrap | null, cid: string): string {
  return boot?.characters.find((c) => c.id === cid)?.name ?? '';
}

// ---------------------------------------------------------------------------
// 底部 Tab：消息 / 通讯录 / 发现 / 我（四格顺序：消息 → 角色 → 发现 → 我）。
// 「生活」不再占 Tab，收进「发现 → 她的生活」（Life 栈页，带返回）。
// ---------------------------------------------------------------------------

function MainTabs() {
  const { theme } = useTheme();
  const { width } = useWindowDimensions();
  const boot = useApp((s) => s.boot);
  const unread = boot?.unread?.total ?? 0;

  return (
    <Tabs.Navigator
      screenOptions={{
        headerShown: false,
        lazy: true,
        tabBarActiveTintColor: theme.accent,
        tabBarInactiveTintColor: theme.text3,
        tabBarHideOnKeyboard: true,
        tabBarStyle: floatingTabBarStyle(theme, width),
        tabBarLabelStyle: { fontSize: 10.5, lineHeight: 13, fontWeight: '400', letterSpacing: 0.4 },
        tabBarIconStyle: { marginTop: 1 },
      }}
    >
      <Tabs.Screen
        name="Messages"
        component={MessagesScreen}
        options={{
          title: '消息',
          tabBarBadge: unread > 0 ? (unread > 99 ? '99+' : unread) : undefined,
          tabBarBadgeStyle: {
            backgroundColor: theme.danger,
            fontSize: 9,
            minWidth: 16,
            height: 16,
          },
          tabBarIcon: ({ color, size, focused }: { color: string; size: number; focused: boolean }) => (
            <Ionicons
              name={focused ? 'chatbubble-ellipses' : 'chatbubble-ellipses-outline'}
              color={color}
              size={size}
            />
          ),
        }}
      />
      <Tabs.Screen
        name="Cast"
        component={CastScreen}
        options={{
          title: '通讯录',
          tabBarIcon: ({ color, size, focused }: { color: string; size: number; focused: boolean }) => (
            <Ionicons name={focused ? 'people' : 'people-outline'} color={color} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="Discover"
        component={DiscoverScreen}
        options={{
          title: '发现',
          tabBarIcon: ({ color, size, focused }: { color: string; size: number; focused: boolean }) => (
            <Ionicons name={focused ? 'compass' : 'compass-outline'} color={color} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="Me"
        component={MeScreen}
        options={{
          title: '我',
          tabBarIcon: ({ color, size, focused }: { color: string; size: number; focused: boolean }) => (
            <Ionicons name={focused ? 'person' : 'person-outline'} color={color} size={size} />
          ),
        }}
      />
    </Tabs.Navigator>
  );
}

// ---------------------------------------------------------------------------
// 深层路由包装：现有屏是 props 签名（cid / title / onBack），这里把路由参数翻译成 props。
// ---------------------------------------------------------------------------

type ChatNav = NativeStackNavigationProp<RootStackParamList, 'Chat'>;
type GroupNav = NativeStackNavigationProp<RootStackParamList, 'Group'>;
type CreateGroupNav = NativeStackNavigationProp<RootStackParamList, 'CreateGroup'>;
type CallNav = NativeStackNavigationProp<RootStackParamList, 'Call'>;
type WorldNav = NativeStackNavigationProp<RootStackParamList, 'WorldToday'>;

function DirectChatRoute({
  route,
  navigation,
}: {
  route: RouteProp<RootStackParamList, 'Chat'>;
  navigation: ChatNav;
}) {
  const boot = useApp((s) => s.boot);
  const { cid } = route.params;
  return (
    <DirectChat
      cid={cid}
      title={characterName(boot, cid)}
      onBack={() => navigation.goBack()}
      onOpenInfo={() => navigation.navigate('ChatInfo', { cid })}
      onOpenCall={() => navigation.navigate('Call', { cid })}
      onOpenVideoCall={() => navigation.navigate('VideoCall', { cid })}
    />
  );
}

type ChatInfoNav = NativeStackNavigationProp<RootStackParamList, 'ChatInfo'>;

/**
 * 单聊「聊天信息」页（1.8.0）：顶栏「⋯」进入，条目全是本 App 真实能力，
 * 没有一个空壳——通话走 Call / VideoCall，角色卡走 CastProfile，
 * 记忆 / 知识 / 剧情线走各自已有页面，投诉走意见反馈并预填。
 */
function ChatInfoRoute({
  route,
  navigation,
}: {
  route: RouteProp<RootStackParamList, 'ChatInfo'>;
  navigation: ChatInfoNav;
}) {
  const boot = useApp((s) => s.boot);
  const { cid } = route.params;
  const name = characterName(boot, cid);
  return (
    <ChatInfoScreen
      kind="direct"
      targetId={cid}
      title={name}
      onBack={() => navigation.goBack()}
      onOpenProfile={(id) => navigation.navigate('CastProfile', { cid: id })}
      onOpenCall={() => navigation.navigate('Call', { cid })}
      onOpenVideoCall={() => navigation.navigate('VideoCall', { cid })}
      onOpenMemory={() => navigation.navigate('MemoryBank')}
      onOpenKnowledge={() => navigation.navigate('KnowledgeBase')}
      onOpenStoryline={() => navigation.navigate('WorldStoryline')}
      onComplain={() =>
        navigation.navigate('SettingsFeedback', {
          kind: 'complaint',
          content: `关于「${name}」这段对话：`,
        })
      }
    />
  );
}

function GroupChatRoute({
  route,
  navigation,
}: {
  route: RouteProp<RootStackParamList, 'Group'>;
  navigation: GroupNav;
}) {
  const boot = useApp((s) => s.boot);
  const { roomId } = route.params;
  const room = boot?.groups.find((g) => g.room_id === roomId);
  return (
    <GroupChat
      room={roomId}
      title={room?.name ?? route.params.name ?? ''}
      onBack={() => navigation.goBack()}
    />
  );
}

function CreateGroupRoute({ navigation }: { navigation: CreateGroupNav }) {
  return (
    <CreateGroup
      onBack={() => navigation.goBack()}
      onCreated={(roomId, name) => navigation.replace('Group', { roomId, name })}
    />
  );
}

function CallRoute({ route, navigation }: { route: RouteProp<RootStackParamList, 'Call'>; navigation: CallNav }) {
  const boot = useApp((s) => s.boot);
  const { cid } = route.params;
  return <CallScreen cid={cid} title={characterName(boot, cid)} onBack={() => navigation.goBack()} />;
}

type VideoCallNav = NativeStackNavigationProp<RootStackParamList, 'VideoCall'>;

function VideoCallRoute({ route, navigation }: { route: RouteProp<RootStackParamList, 'VideoCall'>; navigation: VideoCallNav }) {
  const boot = useApp((s) => s.boot);
  const { cid } = route.params;
  return (
    <VideoCallScreen
      cid={cid}
      title={characterName(boot, cid)}
      onBack={() => navigation.goBack()}
      onSwitchAudio={() => navigation.replace('Call', { cid })}
    />
  );
}

type CastProfileNav = NativeStackNavigationProp<RootStackParamList, 'CastProfile'>;

function CastProfileRoute({
  route,
  navigation,
}: {
  route: RouteProp<RootStackParamList, 'CastProfile'>;
  navigation: CastProfileNav;
}) {
  const { cid } = route.params;
  return (
    <ProfileScreen
      cid={cid}
      onBack={() => navigation.goBack()}
      onOpenChat={(id) => navigation.navigate('Chat', { cid: id })}
    />
  );
}

function WorldTodayRoute({ navigation }: { navigation: WorldNav }) {
  const boot = useApp((s) => s.boot);
  const cid = activeCid(boot);
  return (
    <Screen padded={false}>
      <AppBar title="今天" onBack={() => navigation.goBack()} />
      <LifeView cid={cid} />
    </Screen>
  );
}

// /discover/life：她的生活（栈页，带返回）。不再是底部 Tab。
function LifeRoute({ route }: { route: RouteProp<RootStackParamList, 'Life'> }) {
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Life'>>();
  return <WorldScreen onBack={() => nav.goBack()} initialCid={route.params?.cid} />;
}

// /settings：独立设置屏（主题 / 字号 / 动效 / 提醒 / 账号 / 关于），不再是「我」页的复刻。
function SettingsRoute() {
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Settings'>>();
  return <SettingsScreen onBack={() => nav.goBack()} />;
}

// /settings/plugins：插件与能力开关 + 配置。
function PluginsRoute() {
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Plugins'>>();
  return <PluginsScreen onBack={() => nav.goBack()} />;
}

// /settings/memories：记忆库（事实 / 情景）检索、编辑、清空。
function MemoryBankRoute() {
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'MemoryBank'>>();
  return <MemoryBankScreen onBack={() => nav.goBack()} />;
}

// /settings/knowledge：知识库入库、删除、检索测试。
function KnowledgeBaseRoute() {
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'KnowledgeBase'>>();
  return <KnowledgeBaseScreen onBack={() => nav.goBack()} />;
}

// /me/profile：「关于我」9 字段编辑，独立成页，不再平铺在「我」页。
function MeProfileRoute() {
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'MeProfile'>>();
  return <ProfileEditScreen onBack={() => nav.goBack()} />;
}

// ---------------------------------------------------------------------------
// 1.8.0 新增栈页：只剩「返回」的屏统一用 makeBackRoute 生成（props 只有 onBack）。
// ---------------------------------------------------------------------------

type AnyNav = NativeStackNavigationProp<RootStackParamList>;

function useSafeBack(navigation: AnyNav): () => void {
  const back = useCallback(() => {
    if (navigation.canGoBack()) {
      navigation.goBack();
    } else if (navigation.getState()?.routeNames?.includes('Main')) {
      navigation.replace('Main');
    }
  }, [navigation]);
  return back;
}

function makeBackRoute(Screen: React.ComponentType<{ onBack: () => void }>) {
  function BackRoute({ navigation }: { navigation: AnyNav }) {
    const back = useSafeBack(navigation);
    return <Screen onBack={back} />;
  }
  BackRoute.displayName = `BackRoute(${Screen.displayName || Screen.name || 'Screen'})`;
  return BackRoute;
}

const SettingsAccountRoute = makeBackRoute(AccountScreen);
const SettingsPasswordRoute = makeBackRoute(ChangePasswordScreen);
const SettingsConsentRoute = makeBackRoute(ConsentScreen2);
const SettingsExportRoute = makeBackRoute(DataExportScreen);
const SettingsDevicesRoute = makeBackRoute(DevicesScreen);
const SettingsAppLockRoute = makeBackRoute(AppLockScreen);
const DeviceSenseRoute = makeBackRoute(DeviceSenseScreen);
const DshEngineRoute = makeBackRoute(DshEngineScreen);
const SettingsAiRoute = makeBackRoute(AiSettingsScreen);
const SettingsVoiceAiRoute = makeBackRoute(VoiceProviderScreen);
const SettingsDiagnosticsRoute = makeBackRoute(DiagnosticsScreen);
// 反馈页支持预填参数（从聊天信息页「投诉」进来），所以单独写路由而不是 makeBackRoute
function SettingsFeedbackRoute({
  route,
  navigation,
}: {
  route: RouteProp<RootStackParamList, 'SettingsFeedback'>;
  navigation: AnyNav;
}) {
  return (
    <FeedbackScreen
      onBack={() => navigation.goBack()}
      initialKind={route.params?.kind}
      initialContent={route.params?.content}
    />
  );
}
const SettingsAboutRoute = makeBackRoute(AboutScreen);

function MarketRoute({ route, navigation }: { route: RouteProp<RootStackParamList, 'Market'>; navigation: AnyNav }) {
  const back = useSafeBack(navigation);
  return (
    <MarketScreen
      onBack={back}
      initialQuery={route.params?.q}
      initialItemId={route.params?.itemId ?? route.params?.item}
    />
  );
}

const NoticesRoute = makeBackRoute(NoticeCenterScreen);
const SearchRoute = makeBackRoute(GlobalSearchScreen);
const FavoritesRoute = makeBackRoute(FavoritesScreen);
const MeInsightsRoute = makeBackRoute(InsightsScreen);
const MeAchievementsRoute = makeBackRoute(AchievementsScreen);
const MeDiaryRoute = makeBackRoute(DiaryScreen);

function CastAssetsRoute({
  route,
  navigation,
}: {
  route: RouteProp<RootStackParamList, 'CastAssets'>;
  navigation: AnyNav;
}) {
  const { cid } = route.params;
  return (
    <AssetsScreen
      cid={cid}
      onBack={() => navigation.goBack()}
      onCreated={(newCid) => navigation.replace('CastProfile', { cid: newCid })}
    />
  );
}

function WorldStorylineRoute({ navigation }: { navigation: AnyNav }) {
  const boot = useApp((s) => s.boot);
  return <StorylineEditorScreen cid={activeCid(boot)} onBack={() => navigation.goBack()} />;
}

function WorldBibleRoute({ navigation }: { navigation: AnyNav }) {
  const boot = useApp((s) => s.boot);
  return <WorldBibleScreen cid={activeCid(boot)} onBack={() => navigation.goBack()} />;
}

// ---------------------------------------------------------------------------
// 冷启动门：本地令牌恢复 + bootstrap；失败给「再试一次」，不留白屏。
// ---------------------------------------------------------------------------

function SplashScreen() {
  const boot = useApp((s) => s.boot);
  const lastError = useApp((s) => s.lastError);
  const start = useApp((s) => s.start);

  const showError = Boolean(lastError) && !boot;
  return (
    <Screen padded={false}>
      {showError ? (
        <ErrorState message={lastError ?? '她还没连上'} retryLabel="重新连接" onRetry={() => void start()} />
      ) : (
        <Loading label="正在回来" />
      )}
    </Screen>
  );
}

// ---------------------------------------------------------------------------
// 深链：scheme `agf`（app.json 已配）。
// agf://chat/{cid}、agf://call/{cid} 落到对应根栈路由；静态段 group/new 先于动态段 group/:roomId。
// ---------------------------------------------------------------------------

const linking: LinkingOptions<RootStackParamList> = {
  prefixes: ['agf://'],
  config: {
    screens: {
      Splash: 'splash',
      Login: 'login',
      Consent: 'consent',
      CreateGroup: 'group/new',
      Group: 'group/:roomId',
      Chat: 'chat/:cid',
      ChatInfo: 'chat/:cid/info',
      Call: 'call/:cid',
      VideoCall: 'video-call/:cid',
      CastProfile: 'cast/:cid',
      CharacterNew: 'character/new',
      // 发现域：/discover/life（她的生活）、/discover/moments（她的日常）
      Life: 'discover/life',
      Moments: 'discover/moments',
      // 旧别名仍指向同一屏（/world/today → 生活页）
      WorldToday: 'world/today',
      Settings: 'settings',
      Plugins: 'settings/plugins',
      MemoryBank: 'settings/memories',
      KnowledgeBase: 'settings/knowledge',
      MeProfile: 'me/profile',
      // 1.8.0 深链
      MeInsights: 'me/insights',
      MeAchievements: 'me/achievements',
      MeDiary: 'me/diary',
      CastAssets: 'cast/:cid/assets',
      Search: 'search',
      Favorites: 'favorites',
      Notices: 'notices',
      SettingsAccount: 'settings/account',
      SettingsPassword: 'settings/account/password',
      SettingsConsent: 'settings/account/consent',
      SettingsExport: 'settings/account/export',
      SettingsDevices: 'settings/account/devices',
      SettingsAppLock: 'settings/app-lock',
      DeviceSense: 'settings/device-sense',
      DshEngine: 'settings/dsh-engine',
      SettingsAi: 'settings/ai',
      SettingsVoiceAi: 'settings/voice-ai',
      SettingsDiagnostics: 'settings/diagnostics',
      SettingsFeedback: 'settings/feedback',
      SettingsAbout: 'settings/about',
      Market: 'market',
      WorldStoryline: 'world/storyline',
      WorldBible: 'world/bible',
      Main: {
        screens: {
          Messages: 'messages',
          Cast: 'cast',
          Discover: 'discover',
          Me: 'me',
        },
      },
    },
  },
  /**
   * 兼容旧深链：`agf://moments` 是 1.3.0 早期发出去的地址，不能断。
   * 这里只做路径归一化，其余仍交给 react-navigation 默认解析。
   */
  getStateFromPath: (path, options) => {
    const normalized =
      path === 'moments'
        ? 'discover/moments'
        : path === 'world/today' || path === 'life'
          ? 'discover/life'
          : path;
    try {
      return defaultGetStateFromPath(normalized, options);
    } catch {
      // 畸形深链（如残缺 `%` 编码）解析失败时回退根路由，不打断导航挂载。
      return defaultGetStateFromPath('/', options);
    }
  },
};

export function Routes({ status }: { status: SessionStatus }) {
  const { theme } = useTheme();
  const navigationRef = useNavigationContainerRef<RootStackParamList>();
  const lastBackRef = useRef(0);

  // 桌宠等根级浮层不在 NavigationContainer 内，借根引用跳转。
  useEffect(() => {
    setRootNavigation({
      navigate: (name, params) => {
        if (navigationRef.current) {
          (
            navigationRef.current as unknown as {
              navigate: (name: string, params?: Record<string, unknown>) => void;
            }
          ).navigate(name, params);
        }
      },
    });
    return () => setRootNavigation(null);
  }, [navigationRef]);

  const navTheme: NavTheme = {
    ...DefaultTheme,
    dark: false,
    colors: {
      ...DefaultTheme.colors,
      primary: theme.accent,
      background: theme.bg,
      card: theme.surface,
      text: theme.text,
      border: theme.line,
      notification: theme.danger,
    },
  };

  // 安卓返回键：非根页直接回退；根 Tab 页连按两次退出，第二次前给提示。
  useEffect(() => {
    const onBack = (): boolean => {
      const nav = navigationRef.current;
      if (nav && nav.canGoBack()) {
        nav.goBack();
        return true;
      }
      // 冷启动深链直达非根栈页时栈内没有 Main：先回主页，不在深链页触发「再按一次退出」。
      const currentName: string | undefined = nav?.getCurrentRoute()?.name;
      if (nav && currentName && currentName !== 'Main' && currentName !== 'Splash') {
        nav.dispatch(CommonActions.reset({ index: 0, routes: [{ name: 'Main' }] }));
        return true;
      }
      const now = Date.now();
      if (now - lastBackRef.current < 2000) {
        lastBackRef.current = 0;
        return false; // 交给默认行为退出应用
      }
      lastBackRef.current = now;
      if (Platform.OS === 'android') ToastAndroid.show('再按一次退出', ToastAndroid.SHORT);
      return true;
    };
    const sub = BackHandler.addEventListener('hardwareBackPress', onBack);
    return () => sub.remove();
  }, [navigationRef]);

  const gated = status === 'ready' || status === 'offline';

  return (
    <NavigationContainer ref={navigationRef} theme={navTheme} linking={linking}>
      <Stack.Navigator key={status} screenOptions={{ headerShown: false }}>
        {status === 'boot' ? <Stack.Screen name="Splash" component={SplashScreen} /> : null}
        {status === 'login' ? <Stack.Screen name="Login" component={AuthScreen} /> : null}
        {status === 'consent' ? <Stack.Screen name="Consent" component={ConsentScreen} /> : null}
        {gated ? (
          <>
            <Stack.Screen name="Main" component={MainTabs} />
            <Stack.Screen name="Chat" component={DirectChatRoute} />
            <Stack.Screen name="ChatInfo" component={ChatInfoRoute} />
            <Stack.Screen name="Group" component={GroupChatRoute} />
            <Stack.Screen name="CreateGroup" component={CreateGroupRoute} />
            <Stack.Screen name="Call" component={CallRoute} />
            <Stack.Screen name="VideoCall" component={VideoCallRoute} />
            <Stack.Screen name="CastProfile" component={CastProfileRoute} />
            <Stack.Screen name="CharacterNew" component={CharacterScreen} />
            <Stack.Screen name="Life" component={LifeRoute} />
            <Stack.Screen name="Moments" component={MomentsScreen} />
            <Stack.Screen name="WorldToday" component={WorldTodayRoute} />
            <Stack.Screen name="Settings" component={SettingsRoute} />
            <Stack.Screen name="Plugins" component={PluginsRoute} />
            <Stack.Screen name="MemoryBank" component={MemoryBankRoute} />
            <Stack.Screen name="KnowledgeBase" component={KnowledgeBaseRoute} />
            <Stack.Screen name="MeProfile" component={MeProfileRoute} />
            <Stack.Screen name="MeInsights" component={MeInsightsRoute} />
            <Stack.Screen name="MeAchievements" component={MeAchievementsRoute} />
            <Stack.Screen name="MeDiary" component={MeDiaryRoute} />
            <Stack.Screen name="CastAssets" component={CastAssetsRoute} />
            <Stack.Screen name="Search" component={SearchRoute} />
            <Stack.Screen name="Favorites" component={FavoritesRoute} />
            <Stack.Screen name="Notices" component={NoticesRoute} />
            <Stack.Screen name="SettingsAccount" component={SettingsAccountRoute} />
            <Stack.Screen name="SettingsPassword" component={SettingsPasswordRoute} />
            <Stack.Screen name="SettingsConsent" component={SettingsConsentRoute} />
            <Stack.Screen name="SettingsExport" component={SettingsExportRoute} />
            <Stack.Screen name="SettingsDevices" component={SettingsDevicesRoute} />
            <Stack.Screen name="SettingsAppLock" component={SettingsAppLockRoute} />
            <Stack.Screen name="DeviceSense" component={DeviceSenseRoute} />
            <Stack.Screen name="DshEngine" component={DshEngineRoute} />
            <Stack.Screen name="SettingsAi" component={SettingsAiRoute} />
            <Stack.Screen name="SettingsVoiceAi" component={SettingsVoiceAiRoute} />
            <Stack.Screen name="SettingsDiagnostics" component={SettingsDiagnosticsRoute} />
            <Stack.Screen name="SettingsFeedback" component={SettingsFeedbackRoute} />
            <Stack.Screen name="SettingsAbout" component={SettingsAboutRoute} />
            <Stack.Screen name="Market" component={MarketRoute} />
            <Stack.Screen name="WorldStoryline" component={WorldStorylineRoute} />
            <Stack.Screen name="WorldBible" component={WorldBibleRoute} />
          </>
        ) : null}
      </Stack.Navigator>
    </NavigationContainer>
  );
}

