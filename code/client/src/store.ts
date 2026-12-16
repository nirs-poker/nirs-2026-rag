import { configureStore } from '@reduxjs/toolkit'
import { useDispatch, useSelector } from 'react-redux'
import workspace from './slices/chatsSlice'
import trainer from './slices/trainerSlice'

export const store = configureStore({ reducer: { workspace, trainer } })
export const useAppDispatch = useDispatch.withTypes<typeof store.dispatch>()
export const useAppSelector = useSelector.withTypes<ReturnType<typeof store.getState>>()
