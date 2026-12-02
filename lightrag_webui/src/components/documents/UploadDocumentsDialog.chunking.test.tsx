import { describe, expect, it } from 'bun:test'
import { axiosInstance, rechunkDocument, uploadDocument } from '@/api/lightrag'

describe('uploadDocument & rechunkDocument chunking API', () => {
  it('posts chunk_strategy and chunk_params to /ops/documents/upload', async () => {
    const calls: Array<{ url?: string; data?: any }> = []
    const origAdapter = axiosInstance.defaults.adapter
    axiosInstance.defaults.adapter = async (config) => {
      calls.push({ url: config.url, data: config.data })
      return {
        data: { status: 'success', message: 'ok', track_id: 'upload-1' },
        status: 200,
        statusText: 'OK',
        headers: {},
        config
      }
    }
    try {
      const file = new File(['hello world'], 'spec.pdf', { type: 'application/pdf' })
      const res = await uploadDocument(file, undefined, {
        strategy: 'P',
        params: { chunk_token_size: 1600, drop_references: true }
      })
      expect(res.status).toBe('success')
      expect(calls).toHaveLength(1)
      expect(calls[0].url).toBe('/ops/documents/upload')
      const fd = calls[0].data as FormData
      expect(fd.get('chunk_strategy')).toBe('P')
      expect(JSON.parse(String(fd.get('chunk_params')))).toEqual({
        chunk_token_size: 1600,
        drop_references: true
      })
    } finally {
      axiosInstance.defaults.adapter = origAdapter
    }
  })

  it('posts doc_id and new strategy to /ops/documents/rechunk', async () => {
    const calls: Array<{ url?: string; data?: any }> = []
    const origAdapter = axiosInstance.defaults.adapter
    axiosInstance.defaults.adapter = async (config) => {
      calls.push({
        url: config.url,
        data: typeof config.data === 'string' ? JSON.parse(config.data) : config.data
      })
      return {
        data: { status: 'success', message: 'rechunking', track_id: 'rechunk-1' },
        status: 200,
        statusText: 'OK',
        headers: {},
        config
      }
    }
    try {
      const res = await rechunkDocument('doc-123', 'R', {
        chunk_token_size: 900,
        chunk_overlap_token_size: 90
      })
      expect(res.status).toBe('success')
      expect(calls).toHaveLength(1)
      expect(calls[0].url).toBe('/ops/documents/rechunk')
      expect(calls[0].data).toEqual({
        doc_id: 'doc-123',
        chunk_strategy: 'R',
        chunk_params: { chunk_token_size: 900, chunk_overlap_token_size: 90 }
      })
    } finally {
      axiosInstance.defaults.adapter = origAdapter
    }
  })
})
