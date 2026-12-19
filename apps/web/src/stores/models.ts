import { create } from "zustand";
import { persist } from "zustand/middleware";

interface ModelState {
  /** 发起运行时选用的模型配置；null 表示跟随默认（组织默认） */
  selectedId: string | null;
  setSelectedId: (id: string | null) => void;
}

export const useModelStore = create<ModelState>()(
  persist(
    (set) => ({
      selectedId: null,
      setSelectedId: (selectedId) => set({ selectedId }),
    }),
    { name: "model-preferences" },
  ),
);
