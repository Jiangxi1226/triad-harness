import { ChatPanel, AppStorage, AgentInterface } from "@earendil-works/pi-web-ui";

const types = {
  ChatPanel: typeof ChatPanel,
  AppStorage: typeof AppStorage,
  AgentInterface: typeof AgentInterface,
};
document.getElementById("app").textContent = `pi-web-ui loaded: ${JSON.stringify(types)}`;
console.log("PI_WEB_UI_OK", types);
