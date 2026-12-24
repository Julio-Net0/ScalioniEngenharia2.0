import { NextResponse } from 'next/server'
import type { NextRequest } from 'next/server'
import { jwtVerify } from 'jose'

// Somente servidor: nunca use o prefixo NEXT_PUBLIC_ nem um valor padrão aqui.
// Sem JWT_SECRET, nenhum token é aceito.
function getSecret(): Uint8Array {
    const secret = process.env.JWT_SECRET
    if (!secret) throw new Error('JWT_SECRET não configurado')
    return new TextEncoder().encode(secret)
}

export async function middleware(request: NextRequest) {
    const { pathname } = request.nextUrl

    if (!pathname.startsWith('/admin')) return NextResponse.next()
    if (pathname === '/admin/login') return NextResponse.next()

    const token =
        request.cookies.get('token')?.value ??
        request.headers.get('authorization')?.replace('Bearer ', '')

    if (!token) {
        return NextResponse.redirect(new URL('/admin/login', request.url))
    }

    if (!process.env.JWT_SECRET) {
        console.error('JWT_SECRET não configurado: acesso ao admin bloqueado')
    }

    try {
        await jwtVerify(token, getSecret())
        return NextResponse.next()
    } catch {
        const response = NextResponse.redirect(new URL('/admin/login', request.url))
        response.cookies.delete('token')
        return response
    }
}

export const config = {
    matcher: ['/admin/:path*'],
}
