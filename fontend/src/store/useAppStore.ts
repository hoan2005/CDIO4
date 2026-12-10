import { create } from 'zustand'
import { geometryFingerprint, mentionedObjects, objectName, relatedObjects } from '@/utils/canvasChatContext'

import { CanvasConflictError, chatService } from '@/services/chatService'

import type {
  AppState,
  CanvasObject,
  CanvasObjectWithMeta,
  Message,
  CanvasDelta,
} from '@/types'


// ============================================================
// HELPER
// ============================================================

/**
 * Tạo ID cho message phía Frontend
 */
function makeId(): string {
  return Math.random()
    .toString(36)
    .slice(2, 9)
}


/**
 * Chuyển CanvasObject thành CanvasObjectWithMeta
 *
 * Backend:
 *
 * {
 *   id,
 *   kind,
 *   ...
 * }
 *
 * Frontend:
 *
 * {
 *   id,
 *   visible,
 *   object
 * }
 */
function wrapObjects(
  objects: CanvasObject[]
): CanvasObjectWithMeta[] {

  return objects.map(object => ({
    id: object.id,
    visible: object.hidden !== true,
    object,
  }))
}

function mergeCanvasObjectUpdate(
  currentObject: CanvasObject,
  updatedObject: CanvasObject,
): CanvasObject {
  const current = currentObject as unknown as Record<string, unknown>
  const update = updatedObject as unknown as Record<string, unknown>
  const merged = { ...current, ...update }

  // 3D update payloads may contain vertex names plus a separate coordinates map,
  // while the renderers consume vertices as { name: [x, y, z] }.
  if (
    update.dimension === '3d'
    && Array.isArray(update.vertices)
    && update.vertices.every(name => typeof name === 'string')
    && update.coordinates !== null
    && typeof update.coordinates === 'object'
    && !Array.isArray(update.coordinates)
    && ['cube', 'pyramid', 'prism', 'polygon'].includes(String(update.kind))
  ) {
    const coordinates = update.coordinates as Record<string, unknown>
    const currentVertices =
      current.vertices !== null
      && typeof current.vertices === 'object'
      && !Array.isArray(current.vertices)
        ? current.vertices as Record<string, unknown>
        : {}
    const vertices = { ...currentVertices }

    for (const name of update.vertices) {
      const position = coordinates[name] ?? coordinates[`point_${name}`]
      if (Array.isArray(position) && position.length === 3) {
        vertices[name] = position
      }
    }

    merged.vertices = vertices
  }

  return merged as unknown as CanvasObject
}


// ============================================================
// ZUSTAND STORE
// ============================================================

export const useAppStore = create<AppState>(
  (set, get) => ({

    // ========================================================
    // STATE
    // ========================================================

    conversationId: null,
    canvasRevision: 0,
    pointModes: {},

    messages: [],

    canvasObjects: [],

    isLoading: false,

    sidebarOpen: true,

    canvasMode: '2d',

    selectedObject: {
      id: null,
      x: null,
      y: null,
    },

    setSelectedObject: (selection) => {
      set({ selectedObject: selection, selectionIds: selection.id ? [selection.id] : [], highlightIds: [] })
    },


    selectionIds: [],
    selectCanvasObjects: (ids, additive = false) => {
      set(state => {
        const current = new Set(additive ? state.selectionIds : [])
        for (const id of ids) {
          if (additive && current.has(id)) current.delete(id)
          else current.add(id)
        }
        const selectionIds = [...current]
        return {selectionIds, selectedObject: {id:selectionIds[selectionIds.length - 1] ?? null, x:null, y:null}, highlightIds: []}
      })
    },
    attachedObjectIds: null,
    setAttachedObjectIds: ids => set({attachedObjectIds: [...new Set(ids)]}),
    highlightIds: [],
    highlightCanvasObjects: ids => set(state => ({
      highlightIds: ids,
      canvasMode: state.canvasObjects.find(item => item.id === ids[0])?.object.dimension === '3d' ? '3d'
        : state.canvasObjects.some(item => item.id === ids[0]) ? '2d' : state.canvasMode,
    })),

    // ========================================================
    // SEND MESSAGE
    // ========================================================

    sendMessage: async (text, attachments, responseMode) => {
      if (get().isLoading) return

      // ------------------------------------------------------
      // Lấy conversation hiện tại
      // ------------------------------------------------------

      const conversationId = get().conversationId ?? crypto.randomUUID()


      // ------------------------------------------------------
      // Tạo message của User
      // ------------------------------------------------------

      const userMessage: Message = {
        id: makeId(),

        role: 'user',

        content: text,
        attachments,

        timestamp: Date.now(),
      }


      // ------------------------------------------------------
      // Tạo loading message
      // ------------------------------------------------------

      const loadingMessage: Message = {
        id: 'loading',

        role: 'assistant',

        content: '',

        timestamp: Date.now(),

        isLoading: true,
      }


      // ------------------------------------------------------
      // Cập nhật UI ngay lập tức
      // ------------------------------------------------------

      set(state => ({

        messages: [
          ...state.messages,

          userMessage,

          loadingMessage,
        ],

        isLoading: true,
        conversationId,

      }))


      try {

        // ====================================================
        // GỌI BACKEND
        // ====================================================

        const {canvasObjects, canvasRevision, attachedObjectIds, selectionIds} = get()
        const scopedIds = (attachedObjectIds ?? selectionIds).filter(id => canvasObjects.some(item => item.id === id))
        const scoped = relatedObjects(canvasObjects, scopedIds)
        const inputs = Object.fromEntries(scoped.map(item => [item.id, geometryFingerprint(item)]))
        const response = await chatService.send({

          conversation_id:
            conversationId,

          message: text,
          response_mode: responseMode,
          selected_object_ids: scopedIds,

        }, attachments, progress => {
          set(state => ({
            messages: state.messages.map(message =>
              message.id === loadingMessage.id ? { ...message, llm_progress: progress } : message,
            ),
          }))
        })


        // ====================================================
        // CẬP NHẬT CONVERSATION
        // ====================================================

        set({
          conversationId: response.conversation_id,
          canvasRevision: response.canvas_revision ?? get().canvasRevision,
          pointModes: response.point_modes ?? get().pointModes,
          ...(response.selected_object_ids && {
            selectedObject: { id: response.selected_object_ids[0] ?? null, x: null, y: null },
            selectionIds: response.selected_object_ids,
          }),
        })


        // ====================================================
        // MESSAGE CỦA AI
        // ====================================================

        const additions = wrapObjects(response.canvas.add)
        const mentioned = mentionedObjects(response.message.content, scopedIds.length ? scoped.concat(additions) : canvasObjects.concat(additions))
        const inferred = scopedIds.length ? scoped : relatedObjects(canvasObjects, mentioned.map(item => item.id))
        const steps = [...new Map([
          ...mentioned.filter(item => item.object.geometry_command),
          ...additions.filter(item => item.object.geometry_command || item.object.kind !== 'point'),
        ].map(item => [item.id,item])).values()]
        const targeted = canvasObjects.filter(item => scopedIds.includes(item.id))
        const aiMessage: Message = {
          canvasContext: {
            revision: canvasRevision,
            references: [...new Map([...targeted, ...mentioned].map(item => [item.id, {id:item.id, label:objectName(item)}])).values()],
            fingerprints: {
              ...Object.fromEntries(inferred.map(item => [item.id, inputs[item.id] ?? geometryFingerprint(item)])),
              ...Object.fromEntries(additions.map(item => [item.id, geometryFingerprint(item)])),
            },
            steps: steps.map(item => ({id:item.id, label:objectName(item)})),
          },

          ...response.message,

          id:
            response.message.id ||
            makeId(),

          role: 'assistant',

          timestamp:
            response.message.timestamp ||
            Date.now(),

        }


        // ====================================================
        // XÓA LOADING MESSAGE
        // VÀ THÊM MESSAGE AI
        // ====================================================

        set(state => ({

          messages: [

            ...state.messages.filter(
              message =>
                message.id !== 'loading'
            ),

            aiMessage,

          ],

        }))


        // ====================================================
        // XỬ LÝ CANVAS
        // ====================================================

        get().applyCanvasDelta(
          response.canvas
        )


        // ====================================================
        // KẾT THÚC LOADING
        // ====================================================

        set({
          isLoading: false,
        })

      } catch (error) {

        console.error(
          'Chat error:',
          error
        )


        // ====================================================
        // ERROR MESSAGE
        // ====================================================

        const errorMessage: Message = {

          id: makeId(),

          role: 'assistant',

          content:
            error instanceof Error ? `⚠️ ${error.message}` : '⚠️ Không thể gửi câu hỏi.',

          timestamp: Date.now(),

        }


        set(state => ({

          isLoading: false,

          messages: [

            ...state.messages.filter(
              message =>
                message.id !== 'loading'
            ),

            errorMessage,

          ],

        }))

      }

    },

    runGeometryCommand: async (command, expectedRevision = get().canvasRevision) => {
      if (get().isLoading) throw new Error('Hãy chờ thao tác hiện tại hoàn tất.')
      const conversationId = get().conversationId ?? crypto.randomUUID()
      set({ conversationId, isLoading: true })
      try {
        const result = await chatService.runGeometryCommand(conversationId, command, expectedRevision)
        if (get().conversationId === conversationId) {
          get().applyCanvasDelta(result.canvas)
          set({ canvasRevision: result.canvas_revision, pointModes: result.point_modes })
        }
        return result
      } catch (error) {
        if (error instanceof CanvasConflictError && get().conversationId === conversationId) {
          const snapshot = await chatService.canvasSnapshot(conversationId)
          const selected = get().selectedObject
          const snapshotIds = new Set(snapshot.objects.map(object => object.id))
          set({
            canvasObjects: wrapObjects(snapshot.objects),
            canvasRevision: snapshot.canvas_revision,
            pointModes: snapshot.point_modes,
            selectionIds: get().selectionIds.filter(id => snapshotIds.has(id)),
            attachedObjectIds: get().attachedObjectIds?.filter(id => snapshotIds.has(id)) ?? null,
            highlightIds: get().highlightIds.filter(id => snapshotIds.has(id)),
            selectedObject: selected.id && snapshotIds.has(selected.id) ? selected : { id: null, x: null, y: null },
          })
        }
        throw error
      } finally {
        if (get().conversationId === conversationId) set({ isLoading: false })
      }
    },

    connectCanvasPoints: async (startPoint: string, endPoint: string) => {
      if (get().isLoading) return
      const conversationId = get().conversationId
      if (!conversationId) {
        set(state => ({
          messages: [
            ...state.messages,
            {
              id: makeId(),
              role: 'assistant',
              content: 'Hãy bắt đầu cuộc trò chuyện trước khi nối các điểm trên canvas.',
              timestamp: Date.now(),
            },
          ],
        }))
        return
      }

      set({ isLoading: true })
      try {
        const { canvas_revision, point_modes, ...line } = await chatService.connectPoints(
          conversationId,
          startPoint,
          endPoint,
        )
        get().addCanvasObjects([line])
        set({ canvasRevision: canvas_revision ?? get().canvasRevision, pointModes: point_modes ?? get().pointModes })
      } catch (error) {
        console.error('Canvas point connection error:', error)
        const detail = error instanceof Error ? error.message : String(error)
        set(state => ({
          messages: [
            ...state.messages,
            {
              id: makeId(),
              role: 'assistant',
              content: `Không thể nối hai điểm ${startPoint} và ${endPoint}: ${detail}`,
              timestamp: Date.now(),
            },
          ],
        }))
      } finally {
        set({ isLoading: false })
      }
    },


    // ========================================================
    // APPLY CANVAS DELTA
    // ========================================================

    applyCanvasDelta: (
      delta: CanvasDelta
    ) => {

      // ------------------------------------------------------
      // ADD
      // ------------------------------------------------------

      if (delta.add.length > 0) {

        get().addCanvasObjects(
          delta.add
        )

      }


      // ------------------------------------------------------
      // UPDATE
      // ------------------------------------------------------

      if (delta.update.length > 0) {

        get().updateCanvasObjects(
          delta.update
        )

      }


      // ------------------------------------------------------
      // REMOVE
      // ------------------------------------------------------

      if (delta.remove.length > 0) {

        get().removeCanvasObjects(
          delta.remove
        )

      }

    },


    // ========================================================
    // ADD CANVAS OBJECTS
    // ========================================================

    addCanvasObjects: (
      objects: CanvasObject[]
    ) => {

      set(state => ({

        canvasObjects: [

          ...state.canvasObjects,

          ...wrapObjects(objects),

        ],

        canvasMode: objects.some(object => object.dimension === '3d')
          ? '3d'
          : objects.some(object => object.dimension === '2d') ? '2d' : state.canvasMode,

      }))

    },


    // ========================================================
    // UPDATE CANVAS OBJECTS
    // ========================================================

    updateCanvasObjects: (
      objects: CanvasObject[]
    ) => {
      // Lập bảng tra cứu theo ID để chỉ cập nhật đúng đối tượng.
      // Dùng tuple `as const` để TypeScript suy luận đúng kiểu Map.
      const updateMap = new Map(
        objects.map(object => [object.id, object] as const)
      )

      // Chỉ thay đổi các object đã tồn tại trong store.
      // Nếu ID từ backend không khớp, giữ nguyên object hiện tại;
      // update không tự thêm object mới vào canvas.
      set(state => ({
        canvasObjects: state.canvasObjects.map(canvasObject => {
          const updatedObject = updateMap.get(canvasObject.id)

          if (!updatedObject) {
            return canvasObject
          }

          return {
            ...canvasObject,
            visible: updatedObject.hidden !== canvasObject.object.hidden && updatedObject.hidden !== undefined
              ? !updatedObject.hidden : canvasObject.visible,

            object: mergeCanvasObjectUpdate(
              canvasObject.object,
              updatedObject,
            ),
          }
        }),
      }))
    },


    // ========================================================
    // REMOVE CANVAS OBJECTS
    // ========================================================

    removeCanvasObjects: (
      ids: string[]
    ) => {

      set(state => ({

        selectionIds: state.selectionIds.filter(id => !ids.includes(id)),
        attachedObjectIds: state.attachedObjectIds?.filter(id => !ids.includes(id)) ?? null,
        highlightIds: state.highlightIds.filter(id => !ids.includes(id)),
        selectedObject: state.selectedObject.id && ids.includes(state.selectedObject.id)
          ? { id: null, x: null, y: null }
          : state.selectedObject,

        canvasObjects:
          state.canvasObjects.filter(
            canvasObject =>
              !ids.includes(
                canvasObject.id
              )
          ),

      }))

    },


    // ========================================================
    // TOGGLE OBJECT
    // ========================================================

    toggleObject: (
      id: string
    ) => {

      set(state => ({

        canvasObjects:
          state.canvasObjects.map(
            canvasObject => {

              if (
                canvasObject.id !== id
              ) {

                return canvasObject

              }


              return {

                ...canvasObject,

                visible:
                  !canvasObject.visible,

              }

            }
          ),

      }))

    },


    // ========================================================
    // REMOVE ONE OBJECT
    // ========================================================

    removeObject: async id => {
      await get().runGeometryCommand({ tool: 'delete_object', target_id: id })
    },


    // ========================================================
    // CLEAR CANVAS
    // ========================================================

    deleteConversation: async () => {
      const { conversationId, isLoading } = get()
      if (isLoading) return
      set({ isLoading: true })
      try {
        if (conversationId) await chatService.deleteConversation(conversationId)
        set({
          conversationId: null, messages: [], canvasObjects: [], canvasRevision: 0, pointModes: {},
          selectionIds: [], attachedObjectIds: null, highlightIds: [],
          selectedObject: { id: null, x: null, y: null },
        })
      } catch {
        set(state => ({ messages: [...state.messages, {
          id: makeId(), role: 'assistant', timestamp: Date.now(),
          content: 'Chưa xóa được hội thoại. Bạn hãy thử lại.',
        }] }))
      } finally {
        set({ isLoading: false })
      }
    },

    clearCanvas: async () => {
      if (get().isLoading) {
        return
      }

      set({ isLoading: true })

      try {
        const response = await chatService.clearCanvas(
          get().conversationId ?? '',
        )

        set({
          conversationId: response.conversation_id,
          canvasRevision: response.canvas_revision ?? get().canvasRevision,
          pointModes: response.point_modes ?? get().pointModes,
        })
        get().applyCanvasDelta(response.canvas)
        set({
          selectedObject: {
            id: null,
            x: null,
            y: null,
          },
        })

        const aiMessage: Message = {
          ...response.message,
          id: response.message.id || makeId(),
          role: 'assistant',
          timestamp: response.message.timestamp || Date.now(),
        }

        set(state => ({
          isLoading: false,
          messages: [...state.messages, aiMessage],
        }))
      } catch (error) {
        console.error('Canvas clear error:', error)
        const detail = error instanceof Error ? error.message : String(error)
        set(state => ({
          isLoading: false,
          messages: [
            ...state.messages,
            {
              id: makeId(),
              role: 'assistant',
              content: `⚠️ Không thể xóa các đối tượng trên canvas: ${detail}`,
              timestamp: Date.now(),
            },
          ],
        }))
      }
    },


    // ========================================================
    // UPDATE POINT
    // ========================================================

    updatePoint: async (id, x, y) => {
      await get().runGeometryCommand({ tool: 'move_point', points: [id], dimension: '2d', coordinates: [x, y] })
    },

    toggleSidebar: () => {

      set(state => ({

        sidebarOpen:
          !state.sidebarOpen,

      }))

    },


    // ========================================================
    // SET CANVAS MODE
    // ========================================================

    setCanvasMode: (
      mode: '2d' | '3d'
    ) => {

      set({

        canvasMode: mode,

      })

    },

  })
)
