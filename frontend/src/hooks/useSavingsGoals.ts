import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import * as goalsApi from '@/api/savingsGoals'
import { PLANNING_KEY } from '@/hooks/usePlanning'
import { NET_WORTH_KEY } from '@/hooks/usePortfolio'
import { TRANSACTIONS_KEY } from '@/hooks/useTransactions'
import type {
  SavingsGoalCreatePayload,
  SavingsGoalSourceCreatePayload,
  SavingsGoalSourceUpdatePayload,
  SavingsGoalUpdatePayload,
  WaterfallExecuteRequest,
} from '@/types'

const GOALS_KEY = ['planning', 'goals'] as const
const WATERFALL_KEY = ['planning', 'waterfall'] as const

export function useSavingsGoals() {
  return useQuery({ queryKey: GOALS_KEY, queryFn: goalsApi.listGoals })
}

export function usePillars(date?: string) {
  return useQuery({
    queryKey: ['planning', 'pillars', date],
    queryFn: () => goalsApi.getPillars(date),
  })
}

export function useWaterfall(date?: string) {
  return useQuery({
    queryKey: [...WATERFALL_KEY, date],
    queryFn: () => goalsApi.getWaterfall(date),
  })
}

// Every goal mutation moves the cascade, and the cascade also reads the
// allocation plan and the primary-expense average — so bust the whole
// planning namespace rather than trying to predict what changed.
function invalidatePlanning(queryClient: ReturnType<typeof useQueryClient>) {
  queryClient.invalidateQueries({ queryKey: PLANNING_KEY })
  // Goals with a date raise alerts, cached under the net-worth key.
  queryClient.invalidateQueries({ queryKey: NET_WORTH_KEY })
}

export function useCreateGoal() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: SavingsGoalCreatePayload) => goalsApi.createGoal(payload),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useUpdateGoal() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: SavingsGoalUpdatePayload }) =>
      goalsApi.updateGoal(id, payload),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useDeleteGoal() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => goalsApi.deleteGoal(id),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useAddGoalSource() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ goalId, accountId, assetId }: { goalId: string; accountId: string; assetId?: string | null }) =>
      goalsApi.addSource(goalId, accountId, assetId),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useAddPacProduct() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ goalId, payload }: { goalId: string; payload: SavingsGoalSourceCreatePayload }) => goalsApi.addProduct(goalId, payload),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useUpdatePacProduct() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ goalId, sourceId, payload }: { goalId: string; sourceId: string; payload: SavingsGoalSourceUpdatePayload }) =>
      goalsApi.updateProduct(goalId, sourceId, payload),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useRemoveGoalSource() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ goalId, sourceId }: { goalId: string; sourceId: string }) =>
      goalsApi.removeSource(goalId, sourceId),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useExecuteWaterfall() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: WaterfallExecuteRequest) => goalsApi.executeWaterfall(payload),
    onSuccess: () => {
      // The only planning mutation that writes transactions, so it has to
      // bust the transaction and net-worth caches as well as its own.
      invalidatePlanning(queryClient)
      queryClient.invalidateQueries({ queryKey: TRANSACTIONS_KEY })
      queryClient.invalidateQueries({ queryKey: NET_WORTH_KEY })
    },
  })
}

export function useGoalTransfers(goalId: string | null, date?: string) {
  return useQuery({
    // Under the planning namespace: every planning and transaction write
    // that could change it already busts PLANNING_KEY.
    queryKey: ['planning', 'goal-transfers', goalId, date],
    queryFn: () => goalsApi.getGoalTransfers(goalId as string, date),
    enabled: !!goalId,
  })
}

export function useLinkAllocation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ goalId, transactionId }: { goalId: string; transactionId: string }) =>
      goalsApi.linkAllocation(goalId, transactionId),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}

export function useUnlinkAllocation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ goalId, allocationId }: { goalId: string; allocationId: string }) =>
      goalsApi.unlinkAllocation(goalId, allocationId),
    onSuccess: () => invalidatePlanning(queryClient),
  })
}
