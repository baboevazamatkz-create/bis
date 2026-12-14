export type Workspace = "id" | "platform";
export interface Route { workspace: Workspace; page: string }
export interface NavGroup { title: string; items: [string, string][] }

export const ID_NAV: NavGroup[] = [
  {title: "Работа", items: [["chat", "Помощник ПТО"], ["project", "Проект"], ["contracts", "Договоры"]]},
  {title: "Документация", items: [["documents", "Исполнительная документация"], ["documents/registry", "Общий реестр"], ["documents/schemes", "Исполнительные схемы"]]},
  {title: "Управление", items: [["libraries", "Базы данных"], ["settings", "Настройки профиля"]]},
];
export const destinations = ID_NAV.flatMap(group => group.items);
export function currentSection(page: string) {
  return destinations.some(([id]) => id === page) ? page : page.split('/')[0];
}
export function routeIcon(id: string) {
  return id === "contracts" ? "facts" : id.split("/").pop() ?? id;
}
export const PLATFORM_NAV = ID_NAV;
const ALIASES: Record<string,string> = {
  overview: "chat", feed: "chat", brain: "chat", pipeline: "documents", aosr: "documents", check: "documents",
  schemes: "documents/schemes",
  "project-reading": "project", facts: "project", sources: "project", archive: "libraries", knowledge: "libraries",
};
export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/");
  const requested = parts[0] === "id" || parts[0] === "platform" ? parts.slice(1).join("/") : parts.join("/");
  const page = ALIASES[requested] ?? requested;
  const subpage = ["project/new", "libraries/voice"].includes(page);
  return { workspace: "id", page: subpage || destinations.some(([id]) => id === page) ? page : "chat" };
}
export function navigate(workspace: Workspace, page: string) { window.location.hash = `/${workspace}/${page}`; }
